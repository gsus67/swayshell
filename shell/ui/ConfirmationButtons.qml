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
    property string cancelLabel: I18n.t("common.cancel")
    property string confirmLabel: I18n.t("common.confirm")
    // A control above the buttons that joins the keyboard cycle while it is visible (for example
    // the acknowledgement of a dangerous change): Tab goes Cancel, Confirm, it, Cancel; Shift+Tab
    // the other way and Up reaches it. It points back to these buttons with `cancelItem`/`confirmItem`.
    property Item extraStop: null
    readonly property Item stop: extraStop && extraStop.visible ? extraStop : null
    readonly property Item cancelItem: cancelButton
    readonly property Item confirmItem: confirmButton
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
        label: row.cancelLabel
        description: row.question === "" ? "" : label + ". " + row.question
        other: confirmButton
        KeyNavigation.tab: confirmButton
        KeyNavigation.backtab: row.stop ? row.stop : confirmButton
        onClicked: if (row.active) row.canceled()
    }

    ConfirmationButton {
        id: confirmButton
        label: row.confirmLabel
        other: cancelButton
        KeyNavigation.tab: row.stop ? row.stop : cancelButton
        KeyNavigation.backtab: cancelButton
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
        KeyNavigation.up: row.stop ? row.stop : other
        KeyNavigation.down: other
        Keys.onReturnPressed: event => row.activate(event)
        Keys.onEnterPressed: event => row.activate(event)
        // Taken here: left unaccepted it would click in IconButton and again in a panel that
        // forwards its keys to this button.
        Keys.onSpacePressed: event => row.activate(event)
        Keys.onPressed: event => { event.accepted = event.isAutoRepeat; }
    }
}
