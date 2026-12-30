pragma ComponentBehavior: Bound
import QtQuick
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

    // Every state read is a new object: only a new question empties what was typed.
    onQuestionIdChanged: field.text = ""

    component Plain: Text {
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    component TextBox: Rectangle {
        id: box
        property string text: ""
        property bool newest: false
        property string fontFamily: Theme.fontFamily
        radius: Theme.controlRadius
        color: Theme.surface

        Flickable {
            id: scroll
            anchors.fill: parent
            anchors.margins: Theme.spacing
            clip: true
            contentWidth: width
            contentHeight: output.height
            // Output follows its newest line; a list to review starts at the top.
            onContentHeightChanged: if (box.newest) contentY = Math.max(0, contentHeight - height)

            Plain {
                id: output
                width: scroll.width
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
            running: view.running
            failed: view.phase === "error"
            description: view.task.status || ""
        }

        Plain {
            objectName: "statusText"
            width: body.width
            text: view.question ? view.question.prompt : view.task.status || ""
        }

        TextBox {
            objectName: "reviewText"
            width: body.width
            height: Theme.rowHeight * 5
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
                model: view.question && view.question.kind === "list" ? view.question.options : []

                IconButton {
                    required property string modelData
                    required property int index
                    objectName: "option" + index
                    width: body.width
                    elideLabel: true
                    label: modelData
                    onClicked: view.answered(view.question.id, modelData)
                }
            }
        }

        Rectangle {
            width: body.width
            height: Theme.rowHeight
            visible: view.kind === "text"
            radius: Theme.controlRadius
            color: Theme.surface

            TextInput {
                id: field
                objectName: "answerField"
                anchors.fill: parent
                anchors.margins: Theme.spacing / 2
                clip: true
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                activeFocusOnTab: true
                Accessible.role: Accessible.EditableText
                Accessible.name: Theme.plainText(view.question ? view.question.prompt : "", 128)
                onAccepted: if (view.kind === "text") view.answered(view.question.id, text)
            }
        }

        Row {
            spacing: Theme.spacing

            IconButton {
                objectName: "yesButton"
                visible: view.kind === "yesno"
                label: I18n.t("task.yes")
                onClicked: view.answered(view.question.id, true)
            }
            IconButton {
                objectName: "noButton"
                visible: view.kind === "yesno"
                label: I18n.t("task.no")
                onClicked: view.answered(view.question.id, false)
            }
            IconButton {
                objectName: "acceptButton"
                visible: view.kind === "text"
                label: I18n.t("task.accept")
                onClicked: view.answered(view.question.id, field.text)
            }
            IconButton {
                objectName: "cancelButton"
                visible: view.running
                enabled: view.task.cancellable === true
                label: I18n.t("installer.cancel")
                onClicked: view.cancelRequested()
            }
            IconButton {
                objectName: "closeButton"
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
            height: Theme.rowHeight * 6
            visible: view.details && view.log !== ""
            text: view.log
            newest: true
            fontFamily: "monospace"
        }
    }
}
