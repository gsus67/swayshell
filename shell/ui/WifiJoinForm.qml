import QtQuick
import qs.core

// Password prompt for a network without a saved profile. The owner keeps it outside its network
// list, which every scan rebuilds. The password lives here only until it is handed to the service.
Column {
    id: form

    required property var network
    property string ssid: ""
    property string security: ""
    property string password: ""
    property string errorKey: ""
    readonly property bool opened: ssid !== ""
    readonly property bool secured: security !== ""
    readonly property bool usable: network?.available === true && network.wifiEnabled === true
    readonly property bool connecting: opened && network?.joiningSsid === ssid
    readonly property bool saved: opened && (network?.wifiProfiles ?? []).some(profile => profile.ssid === ssid)
    readonly property bool busy: network?.busy === true
    // Everything is filled in and only the busy service keeps it from being sent.
    readonly property bool blocked: opened && usable && busy && !connecting
        && network.joinReady(ssid, security, password)
    readonly property bool ready: opened && usable && !busy && network.joinReady(ssid, security, password)
    // Enter (or a click) arrived while the service was busy: say so until it is free again.
    property bool deferred: false
    // Nothing is left to send: only the notice about the temporary profile and Close remain.
    property bool noticeOnly: false
    // The panel shows the service's error elsewhere: not while it is already shown here.
    readonly property bool showsError: visible && errorKey !== "" && errorKey === (network?.errorKey ?? "")
    // The form closed while it had the keyboard focus: the owner puts it back on the network's row.
    signal closed(string ssid)

    visible: opened
    spacing: Theme.menuRowSpacing

    onVisibleChanged: if (!visible) dismiss(false)
    onUsableChanged: if (!usable) dismiss(true)
    // busy drops for an instant between the reads of a chain, so it is checked again once
    // the service has had the chance to start the next one.
    // A Timer child, so the call is dropped with the form.
    onBusyChanged: if (!busy) settleLater.start()
    Timer {
        id: settleLater
        interval: 0
        onTriggered: form.settle()
    }
    function settle(): void { if (!busy) deferred = false; }
    // A profile made elsewhere replaces this form; the one being made here does not, and neither does
    // a leftover that connected after all while the form still names it.
    onSavedChanged: {
        if (!saved || connecting || noticeOnly)
            return;
        if (errorKey === "network.join_cleanup_failed")
            keepNotice();
        else
            dismiss(true);
    }

    function keepNotice(): void {
        // Asked before the field hides and takes the focus with it.
        const inside = focusInside();
        password = "";
        deferred = false;
        noticeOnly = true;
        if (inside)
            focusEntry();
    }

    function open(name: string, protection: string): void {
        if (name !== ssid || noticeOnly) {
            password = "";
            errorKey = "";
            deferred = false;
            noticeOnly = false;
        }
        security = protection;
        ssid = name;
        focusEntry();
    }

    function focusEntry(): void {
        // Place the form before it takes the focus, so that the panel scrolls to where it really is.
        actions.forceLayout();
        for (let item = form; item; item = item.parent) {
            if (item.forceLayout)
                item.forceLayout();
        }
        const entry = noticeOnly ? closeButton : secured ? field.textInput : connectButton;
        entry.forceActiveFocus(Qt.TabFocusReason);
    }

    function focusInside(): bool {
        for (let item = form.Window.activeFocusItem; item; item = item.parent) {
            if (item === form)
                return true;
        }
        return false;
    }

    function dismiss(restore: bool): void {
        if (!opened)
            return;
        const previous = ssid;
        const inside = focusInside();
        ssid = "";
        security = "";
        password = "";
        errorKey = "";
        deferred = false;
        noticeOnly = false;
        if (restore && inside)
            closed(previous);
    }

    function submit(): void {
        if (!ready) {
            deferred = blocked;
            return;
        }
        errorKey = "";
        if (network.joinNetwork(ssid, security, password)) {
            password = "";
            // The earlier «busy» notice is answered: it must not outlive this attempt and hide its error.
            deferred = false;
        }
    }

    Keys.onEscapePressed: dismiss(true)

    Connections {
        target: form.network ?? null
        ignoreUnknownSignals: true
        function onJoinFinished(name: string, ok: bool, key: string): void {
            if (name !== form.ssid)
                return;
            if (ok && key === "") {
                form.dismiss(true);
                return;
            }
            form.errorKey = key;
            // Connected, or the network has a profile by now, but with something to say: there is no
            // password left to ask for.
            if (ok || form.saved)
                form.keepNotice();
            else if (form.focusInside())
                form.focusEntry();
        }
    }

    Text {
        width: parent.width
        text: Theme.plainText(form.ssid, 80)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    ThemedField {
        id: field
        objectName: "wifiJoinPassword"
        width: parent.width
        visible: form.secured && !form.noticeOnly
        password: true
        maximumLength: 128
        placeholder: I18n.t("network.join_password")
        text: form.password
        invalid: form.password !== "" && !form.network.joinReady(form.ssid, form.security, form.password)
        onEdited: value => {
            form.password = value;
            form.errorKey = "";
        }
        description: status.text
        onAccepted: form.submit()
    }

    Text {
        id: status
        objectName: "wifiJoinStatus"
        width: parent.width
        visible: text !== ""
        text: form.connecting ? I18n.t("network.join_connecting")
            : field.invalid ? I18n.t("network.join_password_invalid")
            : form.deferred ? I18n.t("network.join_busy")
            : I18n.t(form.errorKey, {name: form.network?.joinLeftover ?? ""})
        Accessible.role: Accessible.AlertMessage
        Accessible.name: text
        // Screen readers are told about it: the focus stays in the field.
        onTextChanged: () => {
            if (status.text !== "" && status.Accessible.announce)
                status.Accessible.announce(status.text);
        }
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: form.connecting ? Theme.muted : Theme.warning
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    // Swallows the repeats of a held key: the one that chose an open network must not also connect it.
    Item {
        id: repeats
        Keys.onPressed: event => event.accepted = event.isAutoRepeat
    }

    Row {
        id: actions
        spacing: Theme.menuRowSpacing

        IconButton {
            id: connectButton
            objectName: "wifiJoinConnect"
            visible: !form.noticeOnly
            Keys.forwardTo: [repeats]
            label: I18n.t("network.connect_profile")
            // Looks disabled while the service is busy, but still answers with the notice.
            interactive: form.ready || form.blocked
            opacity: form.ready ? 1 : Theme.disabledControlOpacity
            onClicked: form.submit()
        }
        // While connecting this only closes the form: the attempt goes on.
        IconButton {
            id: closeButton
            objectName: "wifiJoinCancel"
            // The focus may land here while the key that sent the form is still held.
            Keys.forwardTo: [repeats]
            label: I18n.t(form.connecting || form.noticeOnly ? "common.close" : "common.cancel")
            onClicked: form.dismiss(true)
        }
    }
}
