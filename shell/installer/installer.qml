import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.Io

// Standalone installer window. It only talks to scripts/install.sh through the files
// of SWAYSHELL_INSTALLER_DIR: catalog.json and state.json in, answers.json out.
ShellRoot {
    id: root

    // A short-lived window: nothing reloads it while the installer is still writing the tree.
    settings.watchFiles: false

    readonly property string directory: String(Quickshell.env("SWAYSHELL_INSTALLER_DIR") || "")
    // Demonstration and tests: answer by itself and close when done.
    readonly property bool automatic: !!Quickshell.env("SWAYSHELL_INSTALLER_AUTO")
    readonly property var catalog: parse(catalogFile.text())
    readonly property var spanish: parse(spanishFile.text())
    readonly property var english: parse(englishFile.text())
    property var progress: ({})
    property string lang: catalog.lang || "es"
    property string themeName: catalog.theme || ""
    property var modules: ({})
    property var optional: ({})
    property bool ttyLogin: true
    property bool details: false
    property bool answered: false
    property bool writing: false
    property int attempts: 0
    property string pendingAnswer: ""
    property bool finished: false
    readonly property string phase: progress.phase || "questions"
    readonly property var warnings: progress.warnings || []
    readonly property var palette: (catalog.themes || []).find(item => item.id === themeName) || ({})
    readonly property color base: palette.base || "#1e1e2e"
    readonly property color surface: palette.surface || "#313244"
    readonly property color ink: palette.text || "#cdd6f4"
    readonly property color muted: palette.muted || "#a6adc8"
    readonly property color accent: palette.accent || "#89b4fa"
    readonly property color critical: palette.critical || "#f38ba8"
    readonly property color edge: Qt.rgba(ink.r, ink.g, ink.b, 0.16)
    // Interface text size in percent (textScale of config.json, which scripts/installer_ui.py puts in the
    // catalog): 100 when it is missing or invalid, so before the setting exists the window looks as
    // it always did.
    readonly property int textScale: [100, 115, 130, 150].includes(catalog.textScale) ? catalog.textScale : 100
    // The window never grows past the smallest screen, and never shrinks under its size at 100 %.
    readonly property int smallestWidth: Quickshell.screens.reduce(
        (least, screen) => Math.min(least, screen.width), 1 << 30)
    readonly property int smallestHeight: Quickshell.screens.reduce(
        (least, screen) => Math.min(least, screen.height), 1 << 30)

    // A size in pixels at 100 %, grown with the text.
    function sz(size) {
        return Math.round(size * textScale / 100);
    }

    function fit(size, available) {
        return Math.max(size, Math.min(sz(size), available - 32));
    }

    function parse(text) {
        try {
            const data = JSON.parse(text);
            return data && typeof data === "object" ? data : {};
        } catch (error) {
            return {};
        }
    }

    function tr(key, args = {}) {
        const message = (lang === "en" ? english[key] : spanish[key]) || spanish[key] || key;
        return message.replace(/\{(\w+)\}/g, (match, name) => name in args ? String(args[name]) : match);
    }

    // A map entry, or the default when the user has not touched it.
    function chosen(map, id, fallback) {
        return id in map ? map[id] : fallback;
    }

    function choose(map, id, value) {
        const copy = Object.assign({}, map);
        copy[id] = value;
        return copy;
    }

    // The answer counts as given only once the file is written; a failed write is retried.
    function answer(action) {
        if (answered || writing)
            return;
        const selected = (catalog.optional || []).filter(item => chosen(optional, item.id, true));
        pendingAnswer = JSON.stringify({
            action: action,
            lang: lang,
            theme: themeName,
            modules: modules,
            optional: selected.map(item => item.id),
            ttyLogin: ttyLogin
        });
        attempts = 0;
        writing = true;
        answerFile.setText(pendingAnswer);
    }

    function receive(text) {
        const data = parse(text);
        if (!data.phase)
            return;
        progress = data;
        if (data.phase === "cancelled") {
            Qt.quit();
        } else if ((data.phase === "done" || data.phase === "error") && !finished) {
            finished = true;
            seenFile.setText("1");
            if (automatic) {
                console.log("INSTALLER " + data.phase + " " + data.percent + " " + lang + " "
                            + tr("installer.done_title") + " " + (data.log || []).length);
                closing.start();
            }
        }
    }

    Component.onCompleted: readyFile.setText("1")

    FileView {
        id: catalogFile
        path: root.directory + "/catalog.json"
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: spanishFile
        path: Quickshell.shellPath("../../i18n/es.json")
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: englishFile
        path: Quickshell.shellPath("../../i18n/en.json")
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: stateFile
        path: root.directory + "/state.json"
        printErrors: false
        onLoaded: root.receive(text())
    }

    FileView {
        id: answerFile
        path: root.directory + "/answers.json"
        preload: false
        atomicWrites: true
        blockWrites: true
        printErrors: false
        onSaved: {
            root.writing = false;
            root.answered = true;
        }
        onSaveFailed: {
            root.attempts += 1;
            if (root.attempts < 3)
                retryAnswer.start();
            else
                root.writing = false;
        }
    }

    Timer {
        id: retryAnswer
        interval: 300
        onTriggered: answerFile.setText(root.pendingAnswer)
    }

    FileView {
        id: readyFile
        path: root.directory + "/ready"
        preload: false
        blockWrites: true
        printErrors: false
    }

    FileView {
        id: seenFile
        path: root.directory + "/seen"
        preload: false
        blockWrites: true
        printErrors: false
    }

    // The final state stays on screen after the installer removes its directory.
    Timer {
        interval: 250
        running: !root.finished
        repeat: true
        onTriggered: stateFile.reload()
    }

    Timer {
        interval: 300
        running: root.automatic
        onTriggered: {
            root.lang = "en";
            const other = (root.catalog.themes || []).find(item => item.id !== root.themeName);
            if (other)
                root.themeName = other.id;
            root.details = true;
            console.log("INSTALLER questions " + root.catalog.themes.length + " " + root.catalog.modules.length
                        + " " + root.catalog.optional.length);
            // Preview only: the size the window asked for, so the test can check it against the screens.
            console.log("INSTALLER window " + root.textScale + " " + window.implicitWidth + "x" + window.implicitHeight
                        + " " + root.smallestWidth + "x" + root.smallestHeight);
            root.answer("install");
        }
    }

    Timer {
        id: closing
        interval: 300
        onTriggered: Qt.quit()
    }

    component Pill: Button {
        id: action
        property color fill
        property color ink
        property color edge
        implicitHeight: root.sz(36)
        leftPadding: root.sz(18)
        rightPadding: root.sz(18)
        background: Rectangle {
            radius: 10
            color: action.fill
            border.width: action.activeFocus ? 2 : 1
            border.color: action.activeFocus ? action.ink : action.edge
            opacity: action.down ? 0.75 : action.hovered ? 0.9 : 1
        }
        contentItem: Text {
            text: action.text
            textFormat: Text.PlainText
            color: action.ink
            font.pixelSize: root.sz(14)
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
    }

    component Toggle: AbstractButton {
        id: toggle
        property color ink
        property color accent
        property color edge
        property string detail: ""
        implicitHeight: Math.max(root.sz(detail ? 40 : 28), labels.implicitHeight + 6)
        checkable: true
        contentItem: Item {
            Rectangle {
                id: track
                anchors.verticalCenter: parent.verticalCenter
                width: root.sz(34)
                height: root.sz(18)
                radius: root.sz(9)
                color: toggle.checked ? toggle.accent : toggle.edge
                border.width: toggle.activeFocus ? 2 : 0
                border.color: toggle.ink
                Rectangle {
                    x: toggle.checked ? root.sz(18) : root.sz(2)
                    y: (track.height - height) / 2
                    width: root.sz(14)
                    height: root.sz(14)
                    radius: root.sz(7)
                    color: "white"
                    Behavior on x {
                        NumberAnimation {
                            duration: 120
                        }
                    }
                }
            }
            Column {
                id: labels
                anchors.left: track.right
                anchors.leftMargin: 10
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                Text {
                    width: parent.width
                    text: toggle.text
                    textFormat: Text.PlainText
                    color: toggle.ink
                    font.pixelSize: root.sz(13)
                    wrapMode: Text.Wrap
                }
                Text {
                    width: parent.width
                    visible: toggle.detail !== ""
                    text: toggle.detail
                    textFormat: Text.PlainText
                    color: toggle.ink
                    opacity: 0.65
                    font.pixelSize: root.sz(11)
                    wrapMode: Text.Wrap
                }
            }
        }
    }

    component Heading: Text {
        textFormat: Text.PlainText
        font.pixelSize: root.sz(13)
        font.bold: true
        topPadding: root.sz(6)
    }

    FloatingWindow {
        id: window
        // Constant: the installer asks Sway to float and centre this title.
        title: "swayshell-installer"
        implicitWidth: root.fit(720, root.smallestWidth)
        implicitHeight: root.fit(520, root.smallestHeight)
        minimumSize: Qt.size(implicitWidth, implicitHeight)
        maximumSize: Qt.size(implicitWidth, implicitHeight)
        color: root.base
        onVisibleChanged: if (!visible) Qt.quit()

        Rectangle {
            id: card
            anchors.fill: parent
            anchors.margins: 16
            radius: 16
            color: root.surface
            border.width: 1
            border.color: root.edge

            Column {
                id: header
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 20
                spacing: 4
                Text {
                    text: "swayshell"
                    color: root.accent
                    font.pixelSize: root.sz(22)
                    font.bold: true
                }
                Text {
                    text: root.tr(root.phase === "questions" ? "installer.subtitle_questions"
                        : root.phase === "install" ? "installer.installing"
                        : root.phase === "error" ? "installer.error_title" : "installer.done_title")
                    textFormat: Text.PlainText
                    color: root.muted
                    font.pixelSize: root.sz(13)
                }
            }

            Flickable {
                id: questions
                visible: root.phase === "questions"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: header.bottom
                anchors.bottom: footer.top
                anchors.margins: 20
                anchors.topMargin: 10
                anchors.bottomMargin: 10
                clip: true
                contentWidth: width
                contentHeight: form.height
                ScrollBar.vertical: ScrollBar {
                    policy: questions.contentHeight > questions.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                }

                Column {
                    id: form
                    width: questions.width - 14
                    spacing: 8

                    Heading {
                        text: root.tr("installer.language")
                        color: root.ink
                    }
                    Row {
                        spacing: 8
                        Repeater {
                            model: [{id: "es", name: "Español"}, {id: "en", name: "English"}]
                            Pill {
                                required property var modelData
                                text: modelData.name
                                fill: root.lang === modelData.id ? root.accent : root.surface
                                ink: root.lang === modelData.id ? root.base : root.ink
                                edge: root.edge
                                onClicked: root.lang = modelData.id
                            }
                        }
                    }

                    Heading {
                        text: root.tr("installer.theme")
                        color: root.ink
                    }
                    Flow {
                        width: parent.width
                        spacing: 8
                        Repeater {
                            model: root.catalog.themes || []
                            AbstractButton {
                                id: themeCard
                                required property var modelData
                                readonly property bool current: root.themeName === modelData.id
                                width: root.sz(148)
                                // The name sits under the miniature: the card is as tall as it needs (92 at 100 %).
                                height: Math.max(root.sz(92), root.sz(68) + themeLabel.implicitHeight + 8)
                                onClicked: root.themeName = modelData.id
                                contentItem: Rectangle {
                                    radius: 10
                                    color: themeCard.modelData.base || root.base
                                    border.width: themeCard.current || themeCard.activeFocus ? 3 : 1
                                    border.color: themeCard.current ? root.accent : root.edge
                                    Rectangle {
                                        x: 8
                                        y: root.sz(8)
                                        width: parent.width - 16
                                        height: root.sz(12)
                                        radius: root.sz(4)
                                        color: themeCard.modelData.surface || root.surface
                                    }
                                    Rectangle {
                                        x: root.sz(14)
                                        y: root.sz(30)
                                        width: root.sz(56)
                                        height: root.sz(30)
                                        radius: root.sz(6)
                                        color: themeCard.modelData.surface || root.surface
                                    }
                                    Rectangle {
                                        x: root.sz(80)
                                        y: root.sz(38)
                                        width: root.sz(44)
                                        height: root.sz(12)
                                        radius: root.sz(6)
                                        color: themeCard.modelData.accent || root.accent
                                    }
                                    Text {
                                        id: themeLabel
                                        x: 10
                                        y: root.sz(68)
                                        width: parent.width - 20
                                        text: (themeCard.current ? "✓ " : "") + themeCard.modelData.id
                                        textFormat: Text.PlainText
                                        color: themeCard.modelData.text || root.ink
                                        font.pixelSize: root.sz(12)
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }
                    }

                    Heading {
                        text: root.tr("installer.modules")
                        color: root.ink
                    }
                    Grid {
                        width: parent.width
                        columns: 3
                        columnSpacing: 10
                        Repeater {
                            model: root.catalog.modules || []
                            Toggle {
                                required property var modelData
                                width: (form.width - 20) / 3
                                text: root.tr(modelData.nameKey)
                                ink: root.ink
                                accent: root.accent
                                edge: root.edge
                                checked: root.chosen(root.modules, modelData.id, modelData.enabled)
                                onClicked: root.modules = root.choose(root.modules, modelData.id, checked)
                            }
                        }
                    }

                    Heading {
                        visible: (root.catalog.required || []).length > 0
                        text: root.tr("installer.required")
                        color: root.ink
                    }
                    Text {
                        visible: (root.catalog.required || []).length > 0
                        width: form.width
                        text: root.tr("installer.required_hint")
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: root.ink
                        opacity: 0.65
                        font.pixelSize: root.sz(11)
                    }
                    // Informative: these are installed when Install is pressed, so they are shown first.
                    Repeater {
                        model: root.catalog.required || []
                        Toggle {
                            required property var modelData
                            width: form.width
                            text: modelData.name
                            enabled: false
                            checked: true
                            ink: root.ink
                            accent: root.accent
                            edge: root.edge
                        }
                    }

                    Heading {
                        visible: (root.catalog.optional || []).length > 0
                        text: root.tr("installer.optional")
                        color: root.ink
                    }
                    Repeater {
                        model: root.catalog.optional || []
                        Toggle {
                            required property var modelData
                            width: form.width
                            text: modelData.name
                            detail: root.tr(modelData.reason)
                            ink: root.ink
                            accent: root.accent
                            edge: root.edge
                            checked: root.chosen(root.optional, modelData.id, true)
                            onClicked: root.optional = root.choose(root.optional, modelData.id, checked)
                        }
                    }

                    Heading {
                        visible: !!root.catalog.ttyLogin
                        text: root.tr("installer.login")
                        color: root.ink
                    }
                    Toggle {
                        visible: !!root.catalog.ttyLogin
                        width: form.width
                        text: root.tr("installer.tty_login")
                        ink: root.ink
                        accent: root.accent
                        edge: root.edge
                        checked: root.ttyLogin
                        onClicked: root.ttyLogin = checked
                    }
                }
            }

            Item {
                visible: root.phase === "install" || root.phase === "error"
                    || (root.phase === "done" && root.details)
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: header.bottom
                anchors.bottom: footer.top
                anchors.margins: 20
                anchors.topMargin: 14
                anchors.bottomMargin: 10

                Column {
                    id: status
                    width: parent.width
                    spacing: 10

                    Rectangle {
                        id: progressTrack
                        width: parent.width
                        height: 10
                        radius: 5
                        color: root.edge
                        Rectangle {
                            id: bar
                            width: parent.width * Math.max(0, Math.min(100, root.progress.percent || 0)) / 100
                            height: parent.height
                            radius: 5
                            color: root.phase === "error" ? root.critical : root.accent
                            clip: true
                            Behavior on width {
                                NumberAnimation {
                                    duration: 400
                                    easing.type: Easing.OutCubic
                                }
                            }
                            Rectangle {
                                width: root.sz(40)
                                height: parent.height
                                radius: 5
                                color: "white"
                                opacity: 0.35
                                NumberAnimation on x {
                                    running: root.phase === "install"
                                    loops: Animation.Infinite
                                    from: -root.sz(40)
                                    to: progressTrack.width
                                    duration: 1600
                                }
                            }
                        }
                    }

                    Rectangle {
                        visible: !!root.progress.password && root.phase === "install"
                        width: parent.width
                        height: root.sz(34)
                        radius: 8
                        color: "transparent"
                        border.width: 2
                        border.color: root.accent
                        Text {
                            anchors.centerIn: parent
                            text: root.tr("installer.password")
                            textFormat: Text.PlainText
                            color: root.ink
                            font.pixelSize: root.sz(14)
                            font.bold: true
                        }
                    }

                    Text {
                        visible: root.phase === "error"
                        width: parent.width
                        text: root.tr("installer.error_code", {status: root.progress.error || "1"}) + "\n"
                              + root.tr("installer.log_path", {path: root.progress.logPath || ""})
                        textFormat: Text.PlainText
                        color: root.ink
                        font.pixelSize: root.sz(13)
                        wrapMode: Text.WrapAnywhere
                    }

                    Repeater {
                        model: root.details ? [] : ["assistant", "dependencies", "optional", "files", "service"]
                        Row {
                            id: step
                            required property string modelData
                            readonly property string value: (root.progress.steps || {})[modelData] || "pending"
                            spacing: 10
                            Rectangle {
                                width: root.sz(22)
                                height: root.sz(22)
                                radius: width / 2
                                color: step.value === "done" ? root.accent
                                    : step.value === "error" ? root.critical : "transparent"
                                border.width: 2
                                border.color: step.value === "running" ? root.accent
                                    : step.value === "pending" ? root.edge : color
                                Text {
                                    anchors.centerIn: parent
                                    text: step.value === "done" ? "✓" : step.value === "error" ? "✕" : ""
                                    color: root.base
                                    font.pixelSize: root.sz(13)
                                    font.bold: true
                                }
                                Item {
                                    anchors.fill: parent
                                    visible: step.value === "running"
                                    Rectangle {
                                        x: 8
                                        y: -2
                                        width: 6
                                        height: 6
                                        radius: 3
                                        color: root.ink
                                    }
                                    RotationAnimation on rotation {
                                        running: step.value === "running"
                                        loops: Animation.Infinite
                                        from: 0
                                        to: 360
                                        duration: 900
                                    }
                                }
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: root.tr("installer.step_" + step.modelData)
                                textFormat: Text.PlainText
                                color: step.value === "pending" ? root.muted : root.ink
                                font.pixelSize: root.sz(14)
                            }
                        }
                    }
                }

                Rectangle {
                    visible: root.details
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: status.bottom
                    anchors.topMargin: 10
                    anchors.bottom: parent.bottom
                    radius: 8
                    color: root.base
                    Flickable {
                        id: logView
                        anchors.fill: parent
                        anchors.margins: 8
                        clip: true
                        contentWidth: width
                        contentHeight: logText.height
                        onContentHeightChanged: contentY = Math.max(0, contentHeight - height)
                        Text {
                            id: logText
                            width: logView.width
                            text: (root.progress.log || []).join("\n")
                            textFormat: Text.PlainText
                            color: root.ink
                            font.family: "monospace"
                            font.pixelSize: root.sz(11)
                            wrapMode: Text.WrapAnywhere
                        }
                    }
                }
            }

            Column {
                visible: root.phase === "done" && !root.details
                anchors.centerIn: parent
                width: parent.width - 60
                spacing: 14
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: root.sz(72)
                    height: root.sz(72)
                    radius: width / 2
                    color: root.accent
                    scale: root.phase === "done" ? 1 : 0.3
                    Behavior on scale {
                        NumberAnimation {
                            duration: 350
                            easing.type: Easing.OutBack
                        }
                    }
                    Text {
                        anchors.centerIn: parent
                        text: "✓"
                        color: root.base
                        font.pixelSize: root.sz(38)
                        font.bold: true
                    }
                }
                Text {
                    width: parent.width
                    text: root.tr("installer.done_hint")
                    textFormat: Text.PlainText
                    color: root.ink
                    font.pixelSize: root.sz(14)
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                }
                // Lo que no se pudo instalar o aplicar: la terminal puede no estar a la vista.
                Flickable {
                    visible: root.warnings.length > 0
                    width: parent.width
                    height: Math.min(warningsText.height, root.sz(140))
                    clip: true
                    contentWidth: width
                    contentHeight: warningsText.height
                    ScrollBar.vertical: ScrollBar {}
                    Text {
                        id: warningsText
                        width: parent.width
                        text: root.warnings.join("\n")
                        textFormat: Text.PlainText
                        color: root.critical
                        font.pixelSize: root.sz(13)
                        wrapMode: Text.Wrap
                    }
                }
                Text {
                    visible: root.warnings.length > 0
                    width: parent.width
                    text: root.tr("installer.log_path", {path: root.progress.logPath || ""})
                    textFormat: Text.PlainText
                    color: root.muted
                    font.pixelSize: root.sz(12)
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WrapAnywhere
                }
            }

            Item {
                id: footer
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.margins: 20
                height: root.sz(36)

                Pill {
                    visible: root.phase !== "questions"
                    anchors.left: parent.left
                    text: root.tr(root.details ? "installer.hide_details" : "installer.details")
                    fill: root.surface
                    ink: root.ink
                    edge: root.edge
                    onClicked: root.details = !root.details
                }

                Row {
                    anchors.right: parent.right
                    spacing: 8
                    Pill {
                        visible: root.phase === "questions"
                        enabled: !root.answered && !root.writing
                        text: root.tr("installer.cancel")
                        fill: root.surface
                        ink: root.ink
                        edge: root.edge
                        onClicked: root.answer("cancel")
                    }
                    Pill {
                        visible: root.phase === "questions"
                        enabled: !root.answered && !root.writing
                        text: root.tr("installer.install")
                        fill: root.accent
                        ink: root.base
                        edge: root.edge
                        onClicked: root.answer("install")
                    }
                    Pill {
                        visible: root.phase === "done" || root.phase === "error"
                        text: root.tr(root.phase === "done" ? "installer.start" : "installer.close")
                        fill: root.accent
                        ink: root.base
                        edge: root.edge
                        onClicked: Qt.quit()
                    }
                }
            }
        }
    }
}
