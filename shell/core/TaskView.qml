pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// One long task: title, bar, one plain sentence and its question. Technical output shows only after asking.
Item {
    id: view

    // state.json of the task: title, phase, status, percent, question, log and cancellable.
    property var task: ({})
    property bool details: false
    readonly property string phase: task.phase || "running"
    readonly property bool running: phase === "running"
    readonly property var question: running ? task.question || null : null
    readonly property string kind: question ? question.kind : ""
    readonly property string log: task.log || ""
    readonly property int questionId: question ? question.id : 0

    signal answered(int id, var value)
    signal cancelRequested()
    signal closeRequested()

    implicitHeight: body.implicitHeight + Theme.spacing * 4

    // Every state read is a new object: only a new question empties what was typed and reads from the start.
    onQuestionIdChanged: {
        field.text = "";
        reviewBox.rewind();
    }

    // What a new stage asks for takes the keyboard: the safe answer, the field, the first option or Close.
    readonly property string stage: running ? kind + questionId : "end"
    onStageChanged: focusLater.restart()
    Component.onCompleted: focusLater.restart()

    Timer {
        id: focusLater
        interval: 0
        onTriggered: view.focusStage()
    }

    function focusStage(): void {
        const target = !running ? closeButton : kind === "yesno" ? noButton
            : kind === "text" ? field.textInput : kind === "list" ? options.itemAt(0) : null;
        // While it only works, no button: a second Enter must not cancel it.
        (target || view).forceActiveFocus();
    }

    // Escape is No, Cancel or Close. A held key answers once.
    Keys.onEscapePressed: event => {
        if (event.isAutoRepeat)
            return;
        if (!running)
            closeRequested();
        else if (kind === "yesno")
            answered(question.id, false);
        else if (task.cancellable === true)
            cancelRequested();
    }

    component Plain: Text {
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    // Text that can be longer than its box: a bar says so, and the keyboard reads it to its end.
    component TextBox: Rectangle {
        id: box
        property string text: ""
        property bool newest: false
        property string fontFamily: Theme.fontFamily
        radius: Theme.controlRadius
        color: Theme.surface
        border.width: Theme.borderWidth
        border.color: scroll.activeFocus ? Theme.accent : Theme.clear
        onNewestChanged: scroll.follow()

        function rewind(): void {
            scroll.contentY = 0;
            scroll.following = true;
            scroll.follow();
        }

        Flickable {
            id: scroll
            objectName: box.objectName + "Area"
            // Output follows its newest line only while the person has not scrolled up.
            property bool following: true
            anchors.fill: parent
            anchors.margins: Theme.spacing
            clip: true
            contentWidth: width - scrollBar.implicitWidth - Theme.menuRowSpacing
            contentHeight: output.height
            boundsBehavior: Flickable.StopAtBounds
            activeFocusOnTab: true
            Accessible.role: Accessible.StaticText
            Accessible.name: Theme.plainText(box.text.replace(/\n/g, " "), 20000)
            onContentYChanged: following = contentY >= contentHeight - height - 1
            onContentHeightChanged: follow()
            onHeightChanged: follow()
            ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

            function moveTo(y: real): void {
                contentY = Math.max(0, Math.min(contentHeight - height, y));
            }
            function follow(): void {
                if (box.newest && following)
                    moveTo(contentHeight - height);
            }

            Keys.onPressed: event => {
                const line = Theme.bodyFontSize * 2;
                const page = height * 0.8;
                const moves = {[Qt.Key_Up]: contentY - line, [Qt.Key_Down]: contentY + line,
                    [Qt.Key_PageUp]: contentY - page, [Qt.Key_PageDown]: contentY + page,
                    [Qt.Key_Home]: 0, [Qt.Key_End]: contentHeight};
                if (moves[event.key] === undefined)
                    return;
                moveTo(moves[event.key]);
                event.accepted = true;
            }

            Plain {
                id: output
                width: scroll.contentWidth
                text: box.text
                wrapMode: Text.WrapAnywhere
                font.family: box.fontFamily
            }
        }
    }

    Column {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing * 2
        spacing: Theme.spacing

        Plain {
            width: body.width
            text: view.task.title || ""
            font.bold: true
        }

        ProgressTrack {
            width: body.width
            percent: view.phase === "done" ? 100 : view.task.percent ?? -1
            // While a question waits for the person, nothing is being worked on.
            running: view.running && view.question === null
            failed: view.phase === "error"
            description: view.task.status || ""
        }

        Plain {
            id: status
            objectName: "statusText"
            width: body.width
            text: view.question ? view.question.prompt : view.task.status || ""
            Accessible.role: Accessible.AlertMessage
            Accessible.name: text
            // Screen readers are told each new sentence: the focus is on a button or on none.
            onTextChanged: () => {
                if (status.text !== "" && status.Accessible.announce)
                    status.Accessible.announce(status.text);
            }
        }

        TextBox {
            id: reviewBox
            objectName: "reviewText"
            width: body.width
            height: Theme.scaled(140)
            visible: text !== ""
            // A task that only printed what will change must still show it before the person accepts.
            text: view.question ? view.question.text || (view.kind === "yesno" ? view.log : "") : ""
            newest: view.question !== null && !view.question.text
        }

        Column {
            width: body.width
            spacing: Theme.spacing
            visible: view.kind === "list"

            Repeater {
                id: options
                // By count: a later state of the same question keeps the buttons, and the focus on one.
                model: view.kind === "list" ? view.question?.options?.length ?? 0 : 0

                IconButton {
                    required property int index
                    objectName: "option" + index
                    width: body.width
                    elideLabel: true
                    ignoreAutoRepeat: true
                    label: view.question?.options?.[index] ?? ""
                    onClicked: view.answered(view.question.id, view.question.options[index])
                }
            }
        }

        ThemedField {
            id: field
            objectName: "answerField"
            width: body.width
            implicitHeight: Theme.scaled(Theme.rowHeight)
            visible: view.kind === "text"
            placeholder: view.question ? view.question.prompt : ""
            onEdited: value => text = value
            onAccepted: if (view.kind === "text") view.answered(view.question.id, text)
        }

        Row {
            spacing: Theme.spacing

            IconButton {
                objectName: "yesButton"
                ignoreAutoRepeat: true
                visible: view.kind === "yesno"
                label: I18n.t("task.yes")
                onClicked: view.answered(view.question.id, true)
            }
            IconButton {
                id: noButton
                objectName: "noButton"
                ignoreAutoRepeat: true
                visible: view.kind === "yesno"
                label: I18n.t("task.no")
                onClicked: view.answered(view.question.id, false)
            }
            IconButton {
                objectName: "acceptButton"
                ignoreAutoRepeat: true
                visible: view.kind === "text"
                label: I18n.t("task.accept")
                onClicked: view.answered(view.question.id, field.text)
            }
            IconButton {
                objectName: "cancelButton"
                ignoreAutoRepeat: true
                // A yes or no question already has its way out.
                visible: view.running && view.kind !== "yesno"
                enabled: view.task.cancellable === true
                label: I18n.t("installer.cancel")
                onClicked: view.cancelRequested()
            }
            IconButton {
                id: closeButton
                objectName: "closeButton"
                ignoreAutoRepeat: true
                visible: !view.running
                label: I18n.t("installer.close")
                onClicked: view.closeRequested()
            }
            IconButton {
                objectName: "detailsButton"
                visible: view.log !== ""
                label: I18n.t(view.details ? "installer.hide_details" : "installer.details")
                onClicked: view.details = !view.details
            }
        }

        TextBox {
            objectName: "detailsLog"
            width: body.width
            height: Theme.scaled(168)
            visible: view.details && view.log !== ""
            text: view.log
            newest: true
            fontFamily: "monospace"
        }
    }
}
