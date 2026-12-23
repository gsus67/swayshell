pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// The paired devices (connect, forget) and the search and pairing of new ones, which only the user starts.
// Device names are text from strangers: always plain text, and every action goes by address.
Column {
    id: view

    required property var monitor
    readonly property var paired: monitor?.devices ?? []
    readonly property var found: monitor?.found ?? []
    readonly property var prompt: monitor?.prompt ?? null
    readonly property bool powered: !!monitor?.powered
    readonly property bool idle: !!monitor && !monitor.busy && !monitor.stale
    readonly property bool pairing: !!monitor?.pairing
    readonly property bool typing: prompt?.kind === "pin" || prompt?.kind === "passkey"
    readonly property bool asking: prompt?.kind === "confirm" || prompt?.kind === "authorize"
    // The address whose removal waits for the user's confirmation.
    property string forgetting: ""
    // The typed code is not one the device can take: said next to the field until it changes.
    property bool codeRejected: false
    // The pairing block shows and hides by hand, so the focus is read before its controls disappear.
    property bool pairingShown: false
    // The keyboard was last in the pairing block: only then does it go back to «Buscar» when that ends.
    property bool inPairing: false
    readonly property Item focused: view.Window.activeFocusItem
    // Answering moves the keyboard: the button that receives it waits a moment before it acts.
    readonly property bool settling: settle.running
    spacing: Theme.spacing

    Timer { id: settle; interval: 400 }

    function holdsFocus(item): bool {
        for (let at = view.Window.activeFocusItem; at; at = at.parent)
            if (at === item) return true;
        return false;
    }
    // Rows are kept by address, so a new reading never moves the focus to another device.
    function sync(list, repeater, rows): void {
        let lost = false;
        for (let i = list.count - 1; i >= 0; i--) {
            const address = list.get(i).address;
            if (rows.some(row => row.address === address)) continue;
            lost = lost || holdsFocus(repeater.itemAt(i));
            list.remove(i);
        }
        rows.forEach(row => {
            for (let i = 0; i < list.count; i++) {
                if (list.get(i).address !== row.address) continue;
                list.set(i, row);
                return;
            }
            list.append(row);
        });
        if (lost) searchButton.forceActiveFocus();
    }
    function syncPaired(): void {
        sync(pairedList, pairedRows, paired);
        if (!paired.some(row => row.address === forgetting)) forgetting = "";
    }
    function sendCode(): void {
        if (!typing) return;
        if (!monitor.submitCode(prompt.id, codeField.textInput.text)) {
            codeRejected = true;
            codeField.textInput.forceActiveFocus();
            return;
        }
        settle.restart();
        cancelButton.forceActiveFocus();
    }
    function placeKeyboard(): void {
        if (typing) codeField.textInput.forceActiveFocus();
        else if (prompt?.kind === "display" || (!prompt && pairing && inPairing)) cancelButton.forceActiveFocus();
    }
    onPairedChanged: syncPaired()
    onFoundChanged: sync(foundList, foundRows, found)
    onFocusedChanged: {
        if (holdsFocus(pairingControls)) inPairing = true;
        // Losing a hidden button leaves the focus on no control; only a real one means the user moved.
        else if (focused && (focused.activeFocusOnTab || focused.cursorPosition !== undefined)) inPairing = false;
    }
    onPairingChanged: {
        if (pairing) {
            pairingShown = true;
            // «Emparejar» is unavailable from now on: its keyboard moves to «Cancelar».
            if (focused?.objectName === "bluetoothPair" && holdsFocus(view)) cancelButton.forceActiveFocus();
        } else {
            // Whatever held the keyboard during a pairing goes away with it.
            const back = inPairing && visible;
            pairingShown = false;
            if (back) searchButton.forceActiveFocus();
            inPairing = false;
        }
    }
    // Deferred: the controls of the new question are not on screen yet.
    onPromptChanged: {
        codeField.textInput.text = "";
        codeRejected = false;
        placeKeyboardLater.start();
    }
    Timer {
        id: placeKeyboardLater
        interval: 0
        onTriggered: view.placeKeyboard()
    }
    Component.onCompleted: { pairingShown = pairing; syncPaired(); sync(foundList, foundRows, found); }
    // Closing the view stops whatever it started.
    Component.onDestruction: if (monitor?.release) monitor.release()

    ListModel { id: pairedList }
    ListModel { id: foundList }

    ListRow {
        width: parent.width
        label: I18n.t("bluetooth.paired")
        detail: view.monitor?.busy ? "…" : ""
    }
    Repeater {
        id: pairedRows
        model: pairedList
        Column {
            id: entry
            required property string address
            required property string name
            required property bool connected
            width: view.width
            ListRow {
                width: parent.width
                label: entry.name
                detail: entry.connected ? I18n.t("common.connected") : I18n.t("common.disconnected")
            }
            Row {
                visible: view.forgetting !== entry.address
                spacing: Theme.spacing
                IconButton {
                    objectName: "bluetoothToggle"
                    label: entry.connected ? I18n.t("common.disconnect") : I18n.t("common.connect")
                    description: I18n.t(entry.connected ? "bluetooth.disconnect_named" : "bluetooth.connect_named",
                        {name: entry.name})
                    ignoreAutoRepeat: true
                    // Not while the device just paired is still being connected.
                    interactive: view.idle && view.powered
                        && (entry.connected || !view.monitor?.connecting || view.monitor.target !== entry.address)
                    onClicked: view.monitor.toggleDevice(entry.address)
                }
                IconButton {
                    id: forgetButton
                    objectName: "bluetoothForget"
                    label: I18n.t("bluetooth.forget")
                    description: I18n.t("bluetooth.forget_named", {name: entry.name})
                    ignoreAutoRepeat: true
                    interactive: view.idle
                    onClicked: view.forgetting = entry.address
                }
            }
            Text {
                visible: confirmation.active
                width: parent.width
                wrapMode: Text.Wrap
                text: I18n.t("bluetooth.forget_confirm", {name: entry.name})
                textFormat: Text.PlainText
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
            ConfirmationButtons {
                id: confirmation
                objectName: "bluetoothForgetConfirmation"
                active: view.forgetting === entry.address
                canConfirm: view.idle
                question: I18n.t("bluetooth.forget_confirm", {name: entry.name})
                onCanceled: {
                    view.forgetting = "";
                    forgetButton.forceActiveFocus();
                }
                onConfirmed: {
                    view.forgetting = "";
                    settle.restart();
                    searchButton.forceActiveFocus();
                    view.monitor.forget(entry.address);
                }
            }
        }
    }
    IconButton {
        id: searchButton
        objectName: "bluetoothSearch"
        visible: view.monitor?.canPair === true
        label: view.monitor?.searching ? I18n.t("bluetooth.search_stop") : I18n.t("bluetooth.search")
        ignoreAutoRepeat: true
        interactive: view.powered && !view.monitor?.stale && !view.pairing && !view.settling
        onClicked: {
            if (view.monitor.searching) view.monitor.stopSearch();
            else view.monitor.search();
        }
    }
    ListRow {
        width: parent.width
        visible: !!view.monitor?.searching
        label: I18n.t("bluetooth.searching")
    }
    Repeater {
        id: foundRows
        model: foundList
        Column {
            id: candidate
            required property string address
            required property string name
            width: view.width
            ListRow { width: parent.width; label: candidate.name; detail: candidate.address }
            IconButton {
                objectName: "bluetoothPair"
                label: I18n.t("bluetooth.pair")
                description: I18n.t("bluetooth.pair_named", {name: candidate.name})
                ignoreAutoRepeat: true
                interactive: view.powered && !view.pairing && !view.monitor?.connecting
                onClicked: view.monitor.pair(candidate.address)
            }
        }
    }
    Column {
        id: pairingControls
        width: parent.width
        spacing: Theme.spacing
        visible: view.pairingShown
        Text {
            id: promptText
            objectName: "bluetoothPrompt"
            width: parent.width
            wrapMode: Text.Wrap
            visible: view.prompt !== null
            text: view.prompt ? I18n.t("bluetooth.prompt_" + view.prompt.kind,
                {name: view.monitor.targetName, code: view.prompt.code}) : ""
            Accessible.role: Accessible.AlertMessage
            Accessible.name: Theme.plainText(text, 200)
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
        ThemedField {
            id: codeField
            objectName: "bluetoothCode"
            visible: view.typing
            width: parent.width
            maximumLength: view.prompt?.kind === "passkey" ? 6 : 16
            placeholder: I18n.t("bluetooth.code")
            invalid: view.codeRejected
            onEdited: view.codeRejected = false
            onAccepted: view.sendCode()
        }
        Text {
            objectName: "bluetoothCodeError"
            width: parent.width
            wrapMode: Text.Wrap
            visible: view.typing && view.codeRejected
            text: I18n.t(view.prompt?.kind === "passkey" ? "bluetooth.code_invalid_passkey"
                : "bluetooth.code_invalid_pin")
            Accessible.role: Accessible.AlertMessage
            Accessible.name: text
            textFormat: Text.PlainText
            color: Theme.warning
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
        ConfirmationButtons {
            id: answerButtons
            objectName: "bluetoothAnswer"
            active: view.asking
            canConfirm: view.asking
            question: view.asking ? promptText.text : ""
            // Answering first: the Cancel button of the pairing shows once the question is gone.
            onCanceled: {
                settle.restart();
                view.monitor.answer(view.prompt.id, false);
                cancelButton.forceActiveFocus();
            }
            onConfirmed: {
                settle.restart();
                view.monitor.answer(view.prompt.id, true);
                cancelButton.forceActiveFocus();
            }
        }
        Row {
            spacing: Theme.spacing
            IconButton {
                visible: view.typing
                label: I18n.t("common.confirm")
                ignoreAutoRepeat: true
                onClicked: view.sendCode()
            }
            IconButton {
                id: cancelButton
                objectName: "bluetoothCancelPairing"
                visible: !view.asking
                label: I18n.t("common.cancel")
                // The code to type on the device is announced with the button that gets the keyboard.
                description: view.prompt?.kind === "display" ? label + ". " + promptText.text : ""
                ignoreAutoRepeat: true
                interactive: !view.settling
                onClicked: {
                    view.monitor.cancelPairing();
                    searchButton.forceActiveFocus();
                }
            }
        }
    }
    // What is going on, apart from the outcome of the last action: acting on another device keeps it.
    ListRow {
        objectName: "bluetoothStatus"
        width: parent.width
        visible: label !== ""
        label: view.monitor?.status ?? ""
    }
    ListRow {
        objectName: "bluetoothMessage"
        width: parent.width
        visible: label !== ""
        label: view.monitor?.message ?? ""
    }
}
