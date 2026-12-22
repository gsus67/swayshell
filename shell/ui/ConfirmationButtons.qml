pragma ComponentBehavior: Bound
import QtQuick
import qs.core

// Share focus, keyboard navigation and repeat protection across confirmation prompts.
Row {
    id: row

    property bool active: false
    property bool canConfirm: false
    property int buttonHeight: Theme.rowHeight
    // What is being confirmed; announced with «Cancel», which takes the keyboard when the prompt opens.
    property string question: ""
    readonly property Item focusedButton: confirmButton.focus ? confirmButton : cancelButton
    readonly property bool settling: exitGuard.running
    signal canceled()
    signal confirmed()

    visible: active
    spacing: Theme.spacing
    onActiveChanged: {
        if (active)
            cancelButton.forceActiveFocus();
        else
            exitGuard.restart();
    }

    function activate(event: var): void {
        if (active && !event.isAutoRepeat && focusedButton.interactive)
            focusedButton.clicked();
    }

    Timer { id: exitGuard; interval: 400 }

    ConfirmationButton {
        id: cancelButton
        label: I18n.t("common.cancel")
        description: row.question === "" ? "" : label + ". " + row.question
        other: confirmButton
        onClicked: if (row.active) row.canceled()
    }

    ConfirmationButton {
        id: confirmButton
        label: I18n.t("common.confirm")
        other: cancelButton
        urgent: true
        interactive: row.active && row.canConfirm
        onClicked: if (interactive) row.confirmed()
    }

    component ConfirmationButton: IconButton {
        required property Item other
        height: row.buttonHeight
        highlighted: focus
        KeyNavigation.left: cancelButton
        KeyNavigation.right: confirmButton
        KeyNavigation.up: other
        KeyNavigation.down: other
        KeyNavigation.tab: other
        KeyNavigation.backtab: other
        Keys.onReturnPressed: event => row.activate(event)
        Keys.onEnterPressed: event => row.activate(event)
        // Taken here: left unaccepted it would click in IconButton and again in a panel that
        // forwards its keys to this button.
        Keys.onSpacePressed: event => row.activate(event)
        Keys.onPressed: event => { event.accepted = event.isAutoRepeat; }
    }
}
