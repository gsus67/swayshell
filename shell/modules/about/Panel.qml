pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui
import "../../core/SwayKeys.js" as Sway

FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services
    property bool embedded: false
    // The close button is in the header, so the panel host adds no strip for one. The system menu turns it off:
    // the host's button of that menu is already there.
    property bool ownsCloseButton: true
    signal closeRequested()
    signal backRequested()
    signal menuSearchRequested(string text)

    property string view: "menu"
    property Item selectedItem: null
    property string searchQuery: ""
    readonly property var buttons: contents.visibleChildren.filter(child => child.interactive && typeof child.clicked === "function")
    readonly property var currentItem: buttons.includes(selectedItem) ? selectedItem : buttons[0]
    readonly property var shortcutRows: Sway.shortcutRows(keys.bindings, keys.superPair, keys.variables).map(row => ({
        binding: row.binding,
        index: row.index,
        members: row.members,
        label: row.superAlone ? I18n.t("about.keys.super_alone")
            : row.members.map(member => Sway.displayCombo(member.combo, keys.keyNames)).join(" / "),
        action: row.action ? I18n.t("startmenu.shortcut_" + row.action) : "",
        detail: row.grouped ? I18n.t(row.superAlone ? "about.keys.super_release" : "about.keys.release_combo")
            : row.action ? "" : row.binding.command
    }))
    readonly property var filteredShortcuts: shortcutRows.filter(row => {
        const query = panel.searchQuery.trim().toLowerCase();
        return !query || [row.label, row.binding.mode, row.action, row.detail,
            ...row.members.map(member => member.combo), ...row.members.map(member => member.command),
            ...row.members.map(member => Sway.bindingTitle(member, keys.variables))]
            .some(value => value.toLowerCase().includes(query));
    })

    // Modificadores físicos pulsados y aún no soltados, y los que ya se unieron al
    // borrador desde una tecla: al soltarlos no alternan nada. pressedModifierKeys
    // guarda las claves Qt físicas para que Super_L y Super_R juntos cuenten como
    // un solo toque. Los tres se reinician al perder el foco y al cambiar `pending`.
    property var heldModifiers: []
    property var consumedModifiers: []
    property var pressedModifierKeys: []

    KeybindingsService {
        id: keys
    }

    SystemInfoService {
        id: info

        configDir: keys.configDir
        active: panel.view === "system"
        screen: panel.screen
        cpuService: panel.services?.cpu ?? null
    }

    onViewChanged: {
        if (view === "shortcuts") keys.refresh();
        else keys.cancelEdit();
        searchQuery = "";
        selectedItem = null;
        viewport.contentY = 0;
        panel.forceActiveFocus();
    }

    Connections {
        target: keys

        function onEditIndexChanged(): void {
            panel.resetModifierCapture();
            if (keys.editIndex >= 0 || keys.pending !== null) {
                viewport.contentY = 0;
                if (keys.editIndex >= 0) {
                    typedInput.textInput.focus = false;
                    panel.forceActiveFocus();
                }
            }
        }

        function onPendingChanged(): void {
            // Al abrirse la confirmación lo capturado queda obsoleto: no debe
            // alternarse al soltar las teclas que sigan pulsadas.
            panel.resetModifierCapture();
        }
    }

    implicitWidth: Math.min(Theme.menuWidth, screen?.width ?? Theme.menuWidth)
    implicitHeight: Math.min(Theme.menuHeight, (screen?.height ?? Theme.menuFallbackHeight) * Theme.menuMaxHeightRatio)

    // Sin foco no llegan las teclas: lo capturado se descarta para no alternar
    // modificadores al volver con teclas aún pulsadas.
    onActiveFocusChanged: if (!activeFocus) resetModifierCapture();

    function resetModifierCapture(): void {
        panel.heldModifiers = [];
        panel.consumedModifiers = [];
        panel.pressedModifierKeys = [];
    }

    function back(): bool {
        if (keys.editIndex >= 0 || keys.pending !== null)
            keys.cancelEdit();
        else if (embedded)
            backRequested();
        else if (view !== "menu") {
            const previous = view === "system" ? systemButton : shortcutsButton;
            view = "menu";
            selectedItem = previous;
        } else
            return false;
        return true;
    }

    function navigate(event: var): bool {
        const index = buttons.indexOf(currentItem);
        const step = Theme.menuRowHeight;
        const scrollEnd = Math.max(0, viewport.contentHeight - viewport.height);
        if (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown) {
            const direction = event.key === Qt.Key_PageUp ? -1 : 1;
            selectedItem = null;
            viewport.contentY = Math.max(0, Math.min(scrollEnd, viewport.contentY + direction * viewport.height));
            return true;
        }
        if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
            const direction = event.key === Qt.Key_Up ? -1 : 1;
            if (view !== "system" && buttons.length) {
                selectedItem = buttons[Math.max(0, Math.min(index + direction, buttons.length - 1))];
                viewport.contentY = Math.min(selectedItem.y, Math.max(viewport.contentY,
                    selectedItem.y + selectedItem.height - viewport.height));
            } else {
                viewport.contentY = Math.max(0, Math.min(scrollEnd, viewport.contentY + direction * step));
            }
            return true;
        }
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Right) {
            if (!event.isAutoRepeat && buttons.length)
                currentItem.clicked();
            return true;
        }
        return false;
    }

    Keys.forwardTo: keys.pending !== null ? [confirmation.focusedButton]
        : typedInput.visible && typedInput.inputActiveFocus ? [typedInput.textInput]
        : shortcutSearch.visible && shortcutSearch.inputActiveFocus ? [shortcutSearch.textInput] : []
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Escape || keys.editIndex < 0 && keys.pending === null
                && (event.key === Qt.Key_Left || event.key === Qt.Key_Backspace)) {
            event.accepted = event.isAutoRepeat || panel.back();
            return;
        }
        if (keys.pending !== null)
            return;
        if (keys.editIndex < 0) {
            event.accepted = panel.navigate(event);
            if (!event.accepted && panel.embedded && !shortcutSearch.inputActiveFocus
                    && /[^\x00-\x1f\x7f-\x9f]/.test(event.text)) {
                panel.menuSearchRequested(event.text);
                event.accepted = true;
            }
            return;
        }
        event.accepted = true;

        const mod = Sway.modifierFromQt(event.key);
        if (mod) {
            // Un modificador suelto se alterna al soltarlo; mientras está pulsado
            // solo queda registrado para unirlo a la siguiente tecla.
            const next = Sway.pressModifier(panel.pressedModifierKeys, panel.heldModifiers,
                panel.consumedModifiers, event.key, event.isAutoRepeat);
            panel.pressedModifierKeys = next.pressed;
            panel.heldModifiers = next.held;
            panel.consumedModifiers = next.consumed;
            return;
        }
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            // Enter confirma también con modificadores pulsados y no los consume.
            if (!event.isAutoRepeat) keys.confirmEdit();
            return;
        }
        // La tecla une las flags de Qt (sin el Alt de AltGr, que no es Mod1), los
        // modificadores aún pulsados y los ya alternados: cambiar de tecla nunca
        // pierde lo capturado antes. Si la captura rechaza la tecla no se consume
        // ni se pierde ningún modificador, que sigue disponible para la siguiente.
        const step = Sway.pressKey(panel.heldModifiers, panel.consumedModifiers, event.key,
            event.isAutoRepeat);
        if (!step.accepted || !keys.captureKey(event.key, Sway.mergeModifiers(panel.heldModifiers,
                Sway.modifiersFromQt(event.modifiers))))
            return;
        panel.consumedModifiers = step.consumed;
    }

    Keys.onReleased: event => {
        if (keys.editIndex < 0) return;
        const mod = Sway.modifierFromQt(event.key);
        if (!mod) return;
        event.accepted = true;
        const next = Sway.releaseModifier(panel.pressedModifierKeys, panel.heldModifiers,
            panel.consumedModifiers, event.key, event.isAutoRepeat);
        panel.pressedModifierKeys = next.pressed;
        panel.heldModifiers = next.held;
        panel.consumedModifiers = next.consumed;
        // Un toque alterna el modificador; si ya se unió a una tecla, o siguen
        // pulsadas otras teclas del mismo modificador, no cambia nada.
        if (next.toggle !== null)
            keys.toggleModifier(next.toggle);
    }

    Rectangle {
        id: header
        objectName: "informationHeader"
        anchors { top: parent.top; left: parent.left; right: parent.right; margins: Theme.menuPadding }
        height: Math.max(Theme.menuHeaderHeight, headerTitle.implicitHeight + Theme.spacing,
                         closeButton.visible ? closeButton.implicitHeight : 0)
        radius: Theme.controlRadius
        color: Theme.panelInsetSurface
        border.color: Theme.accent
        border.width: Theme.borderWidth

        IconButton {
            id: backButton
            anchors { top: parent.top; bottom: parent.bottom; left: parent.left }
            width: visible ? height : 0
            visible: panel.embedded || panel.view !== "menu"
            icon: Icons.glyph("previous")
            description: I18n.t("about.back")
            onClicked: panel.back()
        }

        Text {
            id: headerTitle
            anchors { top: parent.top; bottom: parent.bottom; left: backButton.right; right: closeButton.left }
            anchors.leftMargin: backButton.visible ? 0 : Theme.menuRowInset
            anchors.rightMargin: Theme.menuRowInset
            verticalAlignment: Text.AlignVCenter
            text: I18n.t(panel.view === "system" ? "about.menu.system"
                : panel.view === "shortcuts" ? (panel.embedded ? "startmenu.shortcuts" : "about.menu.keys")
                : "startmenu.information")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: panel.embedded ? Theme.muted : Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.Heading
        }

        CloseButton {
            id: closeButton
            objectName: "informationClose"
            anchors { right: parent.right; verticalCenter: parent.verticalCenter }
            width: visible ? implicitWidth : 0
            visible: panel.ownsCloseButton
            onClicked: panel.closeRequested()
        }
    }

    Flickable {
        id: viewport
        objectName: "informationScroll"

        anchors { top: header.bottom; bottom: parent.bottom; left: parent.left; right: parent.right }
        anchors.margins: Theme.menuPadding
        anchors.topMargin: Theme.menuSectionSpacing
        clip: true
        contentWidth: width
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar {
            id: shortcutScrollBar
            objectName: "shortcutScrollBar"
        }

        Column {
            id: contents

            width: viewport.width - shortcutScrollBar.gutterWidth
            spacing: Theme.menuRowSpacing

            // Menú principal
            IconButton {
                id: systemButton
                visible: panel.view === "menu"
                width: contents.width
                icon: Icons.glyph("about")
                label: I18n.t("about.menu.system")
                highlighted: panel.currentItem === systemButton
                onClicked: panel.view = "system"
            }

            IconButton {
                id: shortcutsButton
                visible: panel.view === "menu"
                width: contents.width
                icon: Icons.glyph("keyboard")
                label: I18n.t("about.menu.keys")
                highlighted: panel.currentItem === shortcutsButton
                onClicked: panel.view = "shortcuts"
            }

            // Información del sistema
            Rectangle {
                visible: panel.view === "system"
                width: contents.width
                implicitHeight: identity.implicitHeight + 2 * Theme.spacing
                color: Theme.panelInsetSurface
                radius: Theme.controlRadius

                RowLayout {
                    id: identity
                    anchors.fill: parent
                    anchors.margins: Theme.spacing
                    spacing: Theme.spacing

                    Rectangle {
                        Layout.preferredWidth: Theme.rowHeight + Theme.spacing
                        Layout.preferredHeight: Theme.rowHeight + Theme.spacing
                        color: Theme.panelInsetAccent
                        radius: Theme.controlRadius

                        IconGlyph {
                            anchors.fill: parent
                            text: Icons.glyph("system")
                            inkSize: Theme.rowHeight - Theme.spacing
                            color: Theme.accent
                        }
                    }

                    Notice {
                        Layout.fillWidth: true
                        text: Theme.plainText(info.osName, info.osName.length) || I18n.t("about.row.system")
                        color: Theme.text
                        font.pixelSize: Theme.bodyFontSize + Theme.menuRowSpacing
                        font.bold: true
                        Accessible.role: Accessible.Heading
                    }
                }
            }

            IconButton {
                id: fastfetchButton
                visible: panel.view === "system" && info.hasFastfetch
                width: contents.width
                icon: Icons.glyph("next")
                label: I18n.t("about.system.open")
                highlighted: panel.currentItem === fastfetchButton
                onClicked: info.open()
            }

            Repeater {
                model: panel.view === "system" ? info.sections : []

                Column {
                    id: section
                    required property var modelData

                    width: contents.width
                    spacing: Theme.menuRowSpacing

                    RowLayout {
                        width: section.width
                        spacing: Theme.spacing

                        Notice {
                            Layout.maximumWidth: section.width
                            text: I18n.t(section.modelData.title)
                            font.capitalization: Font.AllUppercase
                            font.pixelSize: Theme.labelFontSize
                            font.bold: true
                            Accessible.role: Accessible.Heading
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: Theme.borderWidth
                            color: Theme.panelInsetAccent
                        }
                    }

                    Repeater {
                        model: section.modelData.rows
                        DetailRow {
                            required property var modelData
                            width: section.width
                            label: I18n.t(modelData.key)
                            value: Theme.plainText(modelData.value, modelData.value.length)
                            icon: Icons.glyph(modelData.icon)
                            percent: info.percentages[modelData.id] ?? -1
                        }
                    }
                }
            }

            Notice {
                visible: panel.view === "shortcuts"
                width: contents.width
                text: keys.editIndex >= 0
                    ? I18n.t("about.keys.edit", {combo: panel.shortcutRows.find(row => row.index === keys.editIndex)?.label ?? ""})
                    : I18n.t("about.keys.hint")
            }

            ThemedField {
                id: shortcutSearch
                objectName: "shortcutSearch"
                width: contents.width
                visible: panel.view === "shortcuts" && keys.editIndex < 0 && keys.pending === null
                text: panel.searchQuery
                placeholder: I18n.t("startmenu.search_shortcuts")
                onEdited: value => {
                    panel.searchQuery = value;
                    panel.selectedItem = null;
                    viewport.contentY = 0;
                }
                keyHandler: event => {
                    if (event.key === Qt.Key_Escape) {
                        if (panel.searchQuery) {
                            panel.searchQuery = "";
                            panel.selectedItem = null;
                            viewport.contentY = 0;
                        } else {
                            panel.back();
                        }
                        return true;
                    }
                    return [Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter].includes(event.key)
                        && panel.navigate(event);
                }
            }

            Column {
                width: contents.width
                visible: panel.view === "shortcuts" && keys.editIndex >= 0
                spacing: Theme.spacing

                Row {
                    width: contents.width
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
                    menuStyle: true
                    label: keys.draft || I18n.t("about.keys.choose_key")
                }

                ThemedField {
                    id: typedInput
                    objectName: "shortcutInput"
                    width: contents.width
                    placeholder: I18n.t("about.keys.type")
                    maximumLength: 64
                    text: keys.typedText
                    invalid: text !== "" && !keys.canConfirm
                    onEdited: value => keys.typedText = value
                    onAccepted: keys.confirmEdit()
                    keyHandler: event => {
                        if (event.key === Qt.Key_Escape) {
                            panel.back();
                            return true;
                        }
                        return false;
                    }
                }

                Flow {
                    width: contents.width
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
                        objectName: "shortcutConfirm"
                        label: I18n.t("common.confirm")
                        interactive: keys.canConfirm && keys.editable
                        highlighted: interactive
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

                IconButton {
                    width: contents.width
                    visible: keys.restorePlan !== null
                    label: I18n.t("about.keys.restore_default")
                    onClicked: keys.restoreDefault()
                }
            }

            Notice {
                visible: panel.view === "shortcuts" && keys.messageKey !== ""
                width: contents.width
                text: Theme.plainText(I18n.t(keys.messageKey, keys.messageArgs), 256)
            }

            ConfirmationButtons {
                id: confirmation
                active: panel.view === "shortcuts" && keys.pending !== null
                canConfirm: !keys.busy
                onCanceled: keys.cancelEdit()
                onConfirmed: keys.confirmPending()
            }

            Notice {
                visible: panel.view === "shortcuts" && panel.filteredShortcuts.length === 0
                    && panel.searchQuery.trim() !== ""
                width: contents.width
                text: I18n.t("startmenu.no_results")
            }

            Repeater {
                model: panel.view === "shortcuts" ? panel.filteredShortcuts : []

                ShortcutRow {
                    id: shortcut

                    required property var modelData
                    objectName: "shortcutRow"
                    width: contents.width
                    comboLabel: modelData.label
                    actionLabel: modelData.action
                    modeLabel: modelData.binding.mode === "default" ? "" : modelData.binding.mode
                    detailText: modelData.detail
                    interactive: !modelData.binding.code && Sway.validMode(modelData.binding.mode)
                        && keys.editable && keys.editIndex < 0 && keys.pending === null
                    editing: modelData.index === keys.editIndex
                    highlighted: panel.currentItem === shortcut
                    onClicked: {
                        shortcutSearch.textInput.focus = false;
                        keys.beginEdit(modelData.index);
                    }
                }
            }
        }
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.BackButton
        onClicked: panel.back()
    }

    component Notice: Text {
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    component DetailRow: Rectangle {
        id: detail
        required property string label
        required property string value
        required property string icon
        required property int percent

        implicitHeight: detailsLayout.implicitHeight + 2 * Theme.menuRowSpacing
        radius: Theme.controlRadius
        color: Theme.panelInsetSurface

        RowLayout {
            id: detailsLayout
            anchors.fill: parent
            anchors.margins: Theme.menuRowSpacing
            spacing: Theme.menuRowSpacing

            IconGlyph {
                Layout.alignment: Qt.AlignTop
                text: detail.icon
                slotSize: Theme.bodyFontSize + Theme.menuRowSpacing
                inkSize: Theme.bodyFontSize
                color: Theme.accent
            }

            Notice {
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: Math.floor(detail.width * 0.35)
                text: detail.label
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: Theme.menuDetailGap

                Notice {
                    Layout.fillWidth: true
                    text: detail.value
                    color: Theme.text
                }

                RowLayout {
                    Layout.fillWidth: true
                    visible: detail.percent >= 0
                    spacing: Theme.menuRowSpacing

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: Theme.sliderTrackHeight
                        radius: Theme.controlRadius
                        color: Theme.panelInsetAccent

                        Rectangle {
                            width: parent.width * Math.max(0, detail.percent) / 100
                            height: parent.height
                            radius: parent.radius
                            color: Theme.accent
                        }
                    }

                    Notice {
                        text: detail.percent + "%"
                        font.pixelSize: Theme.labelFontSize
                    }
                }
            }
        }
    }

    component ShortcutRow: Item {
        id: row

        required property string comboLabel
        required property string actionLabel
        property string modeLabel: ""
        property string detailText: ""
        property bool interactive: true
        property bool highlighted: false
        property bool editing: false
        readonly property int innerWidth: Math.max(0, width - 2 * Theme.menuRowInset)
        readonly property int keyColumnWidth: Math.min(Theme.shortcutKeyWidth,
            Math.floor(Math.max(0, innerWidth - Theme.spacing) * 0.52))
        readonly property bool selectedStyle: editing || highlighted || hover.hovered || activeFocus
        signal clicked()

        implicitHeight: Math.max(modeLabel !== "" ? Theme.menuDetailHeight : Theme.rowHeight + Theme.menuRowSpacing,
            details.implicitHeight + 2 * Theme.menuDetailGap)
        opacity: interactive || editing ? 1 : Theme.disabledControlOpacity
        activeFocusOnTab: interactive
        Accessible.role: interactive ? Accessible.Button : Accessible.StaticText
        Accessible.name: Theme.plainText(actionLabel ? comboLabel + " — " + actionLabel : comboLabel, 128)
        Accessible.description: Theme.plainText(detailText + (modeLabel ? " (" + modeLabel + ")" : ""), 160)
        Accessible.onPressAction: if (interactive) clicked()

        Rectangle {
            anchors.fill: parent
            radius: Theme.controlRadius
            color: row.selectedStyle ? Theme.surfaceGlass : Theme.clear
            border.width: row.editing || row.activeFocus ? Theme.borderWidth : 0
            border.color: Theme.accent
        }

        Item {
            id: keyColumn
            anchors { left: parent.left; leftMargin: Theme.menuRowInset; top: parent.top; bottom: parent.bottom }
            width: row.keyColumnWidth

            Rectangle {
                anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                width: Math.min(parent.width, Math.ceil(keyText.implicitWidth) + 2 * Theme.menuRowSpacing + 2 * Theme.borderWidth)
                height: keyText.implicitHeight + Theme.menuRowSpacing
                radius: Theme.controlRadius
                color: row.selectedStyle ? Theme.panelBackground : Theme.surfaceGlass
                border.width: Theme.borderWidth
                border.color: row.editing ? Theme.accent : Theme.muted

                Text {
                    id: keyText
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
                    anchors.leftMargin: Theme.menuRowSpacing
                    anchors.rightMargin: Theme.menuRowSpacing
                    text: Theme.plainText(row.comboLabel, 48)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignLeft
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }
        }

        Column {
            id: details

            anchors {
                left: keyColumn.right
                leftMargin: Theme.spacing
                right: parent.right
                rightMargin: Theme.menuRowInset
                verticalCenter: parent.verticalCenter
            }
            spacing: Theme.menuDetailGap

            Text {
                width: parent.width
                visible: text !== ""
                text: Theme.plainText(row.actionLabel, 80)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignLeft
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Text {
                objectName: "shortcutCommand"
                width: parent.width
                visible: text !== ""
                text: Theme.plainText(row.detailText, Theme.menuTextLimit)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }

            Text {
                width: parent.width
                visible: text !== ""
                text: Theme.plainText(row.modeLabel, 48)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignLeft
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        HoverHandler {
            id: hover
            enabled: row.interactive
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            enabled: row.interactive
            onTapped: row.clicked()
        }

        Keys.onSpacePressed: if (row.interactive) row.clicked()
        Keys.onReturnPressed: if (row.interactive) row.clicked()
        Keys.onEnterPressed: if (row.interactive) row.clicked()
    }
}
