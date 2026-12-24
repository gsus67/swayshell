pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui
import "BarLayout.js" as BarLayout

FocusScope {
    id: editor

    required property var snapshot
    required property var appearance
    readonly property var writer: snapshot.writer
    readonly property var barLayout: snapshot.data?.barLayout ?? null
    readonly property var sections: ["left", "center", "right"]
    readonly property var sectionKeys: ({
        left: "bar_layout.left", center: "bar_layout.center", right: "bar_layout.right",
        "center-left": "bar_layout.center-left", "center-right": "bar_layout.center-right"
    })
    readonly property var moduleEntries: snapshot.data?.modules ?? []
    // Modules kept behind the tray chevron; they keep their place in the layout.
    // With the tray off there is no chevron and they stay on the bar.
    readonly property var overflow: modules.tray?.enabled ? snapshot.data?.bar?.overflow ?? [] : []
    readonly property var modules: {
        const entries = Object.create(null);
        for (const module of moduleEntries)
            entries[module.id] = module;
        return entries;
    }
    readonly property bool busy: !!pending || snapshot.busy || appearance?.running === true
    readonly property bool ready: !!barLayout && !!writer && !busy && !snapshot.failed
    readonly property bool canRestore: ready && !!initialLayout && sameLayout(barLayout, lastSaved)
        && !sameLayout(barLayout, initialLayout)
    readonly property bool showingOptions: !!selectedModule || !!newGroupSection
    readonly property bool flat: Theme.flatBar
    readonly property string notice: busy ? I18n.t("settings.working")
        : error ? I18n.t(error)
        : snapshot.failed ? I18n.t("settings.load_failed")
        : !writer ? I18n.t("bar_layout.unavailable")
        : flat && !showingOptions ? I18n.t("bar_layout.pills_hint") : ""
    property var initialLayout: null
    property var lastSaved: null
    property var pending: null
    property string error: ""
    property string selectedModule: ""
    property bool wholeGroup: false
    property string newGroupSection: ""
    signal backRequested()

    Keys.onEscapePressed: back()

    function back(): void {
        if (showingOptions) {
            selectedModule = "";
            wholeGroup = false;
            newGroupSection = "";
        } else {
            backRequested();
        }
    }

    function sameLayout(first: var, second: var): bool {
        return JSON.stringify(first) === JSON.stringify(second);
    }

    function sectionName(section: string): string {
        return I18n.t(sectionKeys[section]);
    }

    function moduleName(moduleId: string): string {
        return Theme.plainText(modules?.[moduleId]?.name ?? moduleId, Theme.menuTextLimit);
    }

    function save(next: var): void {
        if (!ready || sameLayout(next, barLayout))
            return;
        pending = {layout: next, initialLayout: canRestore ? initialLayout : barLayout};
        error = "";
        selectedModule = "";
        wholeGroup = false;
        newGroupSection = "";
        writer.saveBarLayout(barLayout, next);
    }

    function saveOverflow(moduleId: string, hidden: bool): void {
        if (!ready)
            return;
        pending = {overflow: true};
        error = "";
        selectedModule = "";
        writer.saveOverflow(moduleId, hidden);
    }

    function options(): var {
        if (!barLayout)
            return [];
        if (newGroupSection) {
            const moduleIds = Object.keys(barLayout).reduce((all, section) =>
                barLayout[section].reduce((ids, group) => ids.concat(group), all), []);
            return moduleIds.map(moduleId => ({
                label: moduleName(moduleId), icon: Icons.moduleGlyph(moduleId),
                run: () => save(BarLayout.relocate(barLayout, moduleId, newGroupSection))
            }));
        }
        const moduleId = selectedModule;
        const movingGroup = wholeGroup;
        const source = BarLayout.locate(barLayout, moduleId);
        if (!source)
            return [];
        const choices = [];
        for (const [offset, key] of [[-1, "bar_layout.earlier"], [1, "bar_layout.later"]]) {
            if (BarLayout.canShift(barLayout, moduleId, offset, movingGroup))
                choices.push({label: I18n.t(key),
                    icon: Icons.glyph(offset < 0 ? "previous" : "next"),
                    run: () => save(BarLayout.shift(barLayout, moduleId, offset, movingGroup))});
        }
        if (!movingGroup && barLayout[source.section][source.group].length > 1)
            choices.push({label: I18n.t("bar_layout.own_group"), icon: Icons.glyph("remove"),
                run: () => save(BarLayout.relocate(barLayout, moduleId, source.section, source.group))});
        for (const section of movingGroup ? Object.keys(barLayout) : sections) {
            if (section !== source.section)
                choices.push({label: I18n.t("bar_layout.move_to", {section: sectionName(section)}),
                    icon: Icons.glyph("next"),
                    run: () => save(BarLayout.relocate(barLayout, moduleId, section, -1, false, movingGroup))});
        }
        if (movingGroup)
            return choices;
        for (const [section, groups] of Object.entries(barLayout)) {
            groups.forEach((members, group) => {
                if (!members.includes(moduleId))
                    choices.push({label: I18n.t("bar_layout.join", {section: sectionName(section),
                        modules: members.map(moduleName).join(", ")}), icon: Icons.glyph("groups"),
                        run: () => save(BarLayout.relocate(barLayout, moduleId, section, group, true))});
            });
        }
        if (moduleId !== "tray") {
            const hidden = overflow.includes(moduleId);
            choices.push({label: I18n.t(hidden ? "bar_layout.from_overflow" : "bar_layout.to_overflow"),
                icon: Icons.glyph(hidden ? "chevron-up" : "chevron-down"),
                run: () => saveOverflow(moduleId, !hidden)});
        }
        return choices;
    }

    Connections {
        target: editor.writer
        function onFinished(success: bool): void {
            if (!editor.pending)
                return;
            if (!success) {
                editor.error = editor.pending.overflow ? "bar_layout.overflow_save_failed"
                    : "bar_layout.save_failed";
            } else if (!editor.pending.overflow) {
                editor.initialLayout = editor.pending.initialLayout;
                editor.lastSaved = editor.pending.layout;
            }
            editor.pending = null;
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.menuRowSpacing

        RowLayout {
            Layout.fillWidth: true

            IconButton {
                objectName: "barLayoutBack"
                icon: Icons.glyph("previous")
                label: I18n.t("bar_layout.back")
                onClicked: editor.back()
            }

            Item { Layout.fillWidth: true }

            IconButton {
                objectName: "restoreBarLayout"
                visible: !editor.showingOptions
                interactive: editor.canRestore
                icon: Icons.glyph("reboot")
                label: I18n.t("bar_layout.restore")
                onClicked: editor.save(editor.initialLayout)
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            Flickable {
                id: overview
                anchors.fill: parent
                visible: !editor.showingOptions
                clip: true
                contentHeight: blocks.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ThemedScrollBar { id: overviewScroll }

                Column {
                    id: blocks
                    width: overview.width - overviewScroll.gutterWidth
                    spacing: Theme.spacing

                    Repeater {
                        model: editor.barLayout ? editor.sections : []

                        delegate: Column {
                            id: block
                            required property string modelData
                            width: blocks.width
                            spacing: Theme.menuRowSpacing

                            RowLayout {
                                width: block.width
                                Text {
                                    Layout.fillWidth: true
                                    text: editor.sectionName(block.modelData)
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: Theme.text
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.bodyFontSize
                                    font.bold: true
                                }
                                IconButton {
                                    objectName: "newGroup-" + block.modelData
                                    icon: Icons.glyph("install")
                                    label: I18n.t("bar_layout.new_group")
                                    interactive: editor.ready && editor.moduleEntries.length > 0
                                    onClicked: editor.newGroupSection = block.modelData
                                }
                            }

                            Repeater {
                                model: block.modelData === "center" ? ["center-left", "center", "center-right"]
                                    .filter(section => section === "center" || editor.barLayout[section].length)
                                    : [block.modelData]

                                delegate: Column {
                                    id: sectionView
                                    required property string modelData
                                    width: block.width
                                    spacing: Theme.menuRowSpacing

                                    Text {
                                        visible: sectionView.modelData !== block.modelData
                                            || editor.barLayout["center-left"].length > 0 && block.modelData === "center"
                                        text: editor.sectionName(sectionView.modelData)
                                        textFormat: Text.PlainText
                                        color: Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.labelFontSize
                                    }

                                    Text {
                                        visible: !editor.barLayout[sectionView.modelData].length
                                        text: I18n.t("bar_layout.empty")
                                        textFormat: Text.PlainText
                                        color: Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.labelFontSize
                                    }

                                    Flow {
                                        width: sectionView.width
                                        spacing: Theme.menuRowSpacing

                                        Repeater {
                                            model: editor.barLayout[sectionView.modelData]
                                            delegate: Rectangle {
                                                id: groupView
                                                required property var modelData
                                                width: Math.min(sectionView.width, chips.naturalWidth + 2 * chips.x)
                                                height: chips.implicitHeight + 2 * chips.y
                                                color: Theme.surfaceGlass
                                                radius: Theme.controlRadius

                                                Flow {
                                                    id: chips
                                                    readonly property real naturalWidth: {
                                                        let width = 0;
                                                        for (const child of children) {
                                                            if (child.visible && child.implicitWidth > 0)
                                                                width += (width > 0 ? spacing : 0) + child.implicitWidth;
                                                        }
                                                        return width;
                                                    }
                                                    x: Theme.menuRowSpacing
                                                    y: x
                                                    width: groupView.width - 2 * x
                                                    spacing: Theme.menuRowSpacing

                                                    IconButton {
                                                        visible: groupView.modelData.length > 1
                                                        objectName: "barGroup-" + groupView.modelData[0]
                                                        icon: Icons.glyph("groups")
                                                        description: I18n.t("bar_layout.group_options")
                                                        interactive: editor.ready
                                                        onClicked: {
                                                            editor.wholeGroup = true;
                                                            editor.selectedModule = groupView.modelData[0];
                                                        }
                                                    }

                                                    Repeater {
                                                        model: groupView.modelData
                                                        delegate: IconButton {
                                                            required property string modelData
                                                            objectName: "barChip-" + modelData
                                                            icon: Icons.moduleGlyph(modelData)
                                                            label: editor.overflow.includes(modelData)
                                                                ? I18n.t("bar_layout.in_overflow",
                                                                    {module: Theme.plainText(editor.moduleName(modelData), 20)})
                                                                : Theme.plainText(editor.moduleName(modelData), 20)
                                                            description: I18n.t("bar_layout.options", {module: editor.moduleName(modelData)})
                                                            // Under the pointer or the focus the chip takes the solid accent
                                                            // and its own ink (accentText): neither text nor muted keeps 4.5:1
                                                            // over the accent, and accentGlass shows the card through it.
                                                            color: hovered || activeFocus ? Theme.accent : Theme.panelBackground
                                                            // The focus ring is the chip's own ink: the default accent ring
                                                            // would vanish into the accent fill and look like the pointer.
                                                            focusRing: Theme.accentText
                                                            // Not usable yet: the button dims itself through `interactive`;
                                                            // a module that is not active is only less prominent, by its
                                                            // muted ink (a faded label would fall under 4.5:1).
                                                            contentColor: hovered || activeFocus ? Theme.accentText
                                                                : editor.modules?.[modelData]?.status === "active"
                                                                ? Theme.text : Theme.muted
                                                            interactive: editor.ready
                                                            onClicked: editor.selectedModule = modelData
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            ColumnLayout {
                anchors.fill: parent
                visible: editor.showingOptions
                spacing: Theme.menuRowSpacing

                Text {
                    Layout.fillWidth: true
                    text: editor.newGroupSection ? I18n.t("bar_layout.pick", {section: editor.sectionName(editor.newGroupSection)})
                        : editor.wholeGroup ? I18n.t("bar_layout.group_options")
                        : I18n.t("bar_layout.options", {module: editor.moduleName(editor.selectedModule)})
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }
                ListView {
                    id: actions
                    objectName: "barLayoutActions"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    model: editor.showingOptions ? editor.options() : []
                    onModelChanged: positionViewAtBeginning()
                    ScrollBar.vertical: ThemedScrollBar { id: actionScroll }

                    delegate: ListRow {
                        id: action
                        required property var modelData
                        width: actions.width - actionScroll.gutterWidth
                        height: Theme.menuRowHeight
                        menuStyle: true
                        label: modelData.label
                        icon: modelData.icon
                        enabled: editor.ready
                        activeFocusOnTab: enabled
                        Accessible.role: Accessible.Button
                        Accessible.name: label
                        Accessible.onPressAction: if (enabled) modelData.run()
                        Keys.onReturnPressed: modelData.run()
                        Keys.onEnterPressed: modelData.run()
                        Keys.onSpacePressed: modelData.run()
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        TapHandler { onTapped: action.modelData.run() }
                    }
                }
            }
        }

        Text {
            Layout.fillWidth: true
            visible: text !== ""
            text: editor.notice
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        IconButton {
            visible: editor.flat && !editor.showingOptions && !!editor.appearance
            interactive: editor.ready
            icon: Icons.glyph("bar-style")
            label: I18n.t("bar_layout.show_pills")
            onClicked: editor.appearance.save("style", "gotas")
        }
    }
}
