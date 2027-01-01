import QtQuick
import qs.core
import qs.ui

Item {
    id: host

    required property var entry
    required property var screen
    required property var services
    property bool suppressClick: false
    property bool vertical: false
    property string barPosition: "top"
    property int barMargin: 0

    signal panelRequested()

    readonly property bool failed: loader.status === Loader.Error
                                   || (loader.status === Loader.Ready && !contractValid)
    readonly property BarModule widget: loader.item as BarModule
    readonly property bool contractValid: widget !== null
    // Optional: only a module with its own menu declares it.
    readonly property bool menuOpen: contractValid && loader.item?.menuOpen === true
    // Only the ids of a list, as a new array: a module can declare anything here and the bar must go on.
    // Not Array.isArray: the list may be a QML one.
    readonly property var replaces: idList(contractValid ? widget.replaces : [])
    readonly property var standsBy: idList(contractValid ? widget.standsBy : [])
    function idList(declared: var): var {
        return typeof declared?.filter === "function"
            ? Array.from(declared).filter(id => typeof id === "string") : [];
    }
    // Another module on this bar already shows this one's status; a failure still shows its warning.
    property bool replaced: false
    // Still being created: what it shows or replaces is not known yet.
    readonly property bool loading: loader.status === Loader.Loading
    // Whether it would be on the bar with nothing standing in for it.
    readonly property bool eligible: failed || (contractValid && widget.available && widget.implicitWidth > 0)
    // Intent must remain true even while an ancestor is hidden.
    readonly property bool wanted: failed || (!replaced && eligible)

    readonly property bool showsText: ["clock", "cpu", "memory", "gpu"].includes(entry.id)
        || (entry.id === "battery" && entry.settings?.["show-percent"] !== false)

    visible: wanted
    clip: vertical
    implicitWidth: failed ? warning.implicitWidth : contractValid ? widget.implicitWidth : 0
    implicitHeight: failed ? warning.implicitHeight : contractValid ? widget.implicitHeight : 0
    width: implicitWidth

    function load(): void {
        // Authorization is checked before instantiation; declarations are not a sandbox.
        if (entry.external === true && entry.trusted !== true)
            return;
        loader.setSource(entry.widget, {
            settings: entry.settings,
            screen: host.screen,
            services: host.services,
            showText: host.showsText,
            vertical: host.vertical,
            barPosition: host.barPosition,
            barMargin: host.barMargin,
            hasPanel: entry.panel !== ""
        });
    }

    function openPanel(): void {
        if (visible && contractValid && entry.panel !== "")
            panelRequested();
    }

    function closeMenu(): void {
        if (contractValid && typeof loader.item?.closeMenu === "function")
            loader.item.closeMenu();
    }

    Component.onCompleted: load()

    Loader {
        id: loader

        anchors.fill: parent
        asynchronous: true
        visible: host.contractValid && status === Loader.Ready
        onStatusChanged: {
            if ((status === Loader.Error || status === Loader.Ready) && host.failed)
                console.warn(warning.description);
        }
    }

    // setSource initializes required properties, but does not keep them bound.
    // Optional services can finish loading or disappear after the widget exists.
    Binding {
        target: loader.item
        property: "services"
        value: host.services
        when: host.contractValid
    }

    Binding {
        target: loader.item
        property: "showText"
        value: host.showsText
        when: host.contractValid
    }

    Binding {
        target: loader.item
        property: "vertical"
        value: host.vertical
        when: host.contractValid
    }

    Binding {
        target: loader.item
        property: "barPosition"
        value: host.barPosition
        when: host.contractValid
    }

    Binding {
        target: loader.item
        property: "barMargin"
        value: host.barMargin
        when: host.contractValid
    }

    Binding {
        target: loader.item
        property: "suppressClick"
        value: host.suppressClick
        when: host.contractValid
    }

    Connections {
        target: host.widget

        function onTogglePanel() {
            host.openPanel();
        }
    }

    IconButton {
        id: warning

        anchors.fill: parent
        compact: true
        radius: Theme.controlRadius
        visible: host.failed
        interactive: false
        staticDisplay: true
        urgent: true
        icon: Icons.glyph("warning")
        description: I18n.t("module.load_error", {name: host.entry.name})
    }
}
