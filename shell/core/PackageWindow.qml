pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import qs.ui
import "../ui/WebIcon.js" as WebIcon

FloatingWindow {
    id: window

    property var firewall: null
    property string catalog: ""
    property string message: ""
    property var entries: []
    // Catálogo de la lectura en curso; vacío si no hay ninguna vigente.
    property string readerCatalog: ""
    property var selectedRefs: []
    property var webIcons: ({})
    property var fetchedIconGroups: ({})
    readonly property var singleFlatpakApps: ({
        heroic: {labelKey: "startmenu.game_heroic", iconGroup: "gaming", summaryKey: ""},
        localsend: {labelKey: "startmenu.localsend", iconGroup: "tools", summaryKey: "startmenu.localsend_summary"},
        bitwarden: {labelKey: "startmenu.bitwarden", iconGroup: "tools", summaryKey: "startmenu.bitwarden_summary"},
        rustdesk: {labelKey: "startmenu.rustdesk", iconGroup: "tools", summaryKey: "startmenu.rustdesk_summary"}
    })
    readonly property bool singleApp: Object.prototype.hasOwnProperty.call(singleFlatpakApps, catalog)
    readonly property bool heroic: catalog === "heroic"
    readonly property bool localsend: catalog === "localsend"
    readonly property bool flatpak: singleApp || catalog === "flatpak-apps"
    readonly property bool needsFlathub: flatpak && !maintenance.data.flathub
    readonly property bool loading: maintenance.loading || (reader.running && readerCatalog === catalog && visible)
    readonly property var filtered: {
        const query = search.text.trim().toLowerCase();
        return query ? entries.filter(entry => entry.name.toLowerCase().includes(query)
            || entry.ref.toLowerCase().includes(query) || entry.summary?.toLowerCase().includes(query)) : entries;
    }

    title: I18n.t(flatpak ? "startmenu.flatpak" : "startmenu.packages")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.85 || 640, Theme.menuWidth * 1.6)
    implicitHeight: Math.min(screen?.height * 0.8 || 480, Theme.menuRowHeight * 14)
    color: Theme.panelBackground

    function openCatalog(flatpak: bool, target: var, capabilities: var, featured = false): void {
        visible = false;
        screen = target;
        const appKey = featured === true ? "heroic"
            : typeof featured === "string" && Object.prototype.hasOwnProperty.call(singleFlatpakApps, featured)
                ? featured : "";
        catalog = appKey || (flatpak ? "flatpak-apps" : "native-packages");
        maintenance.loading = false;
        maintenance.data = capabilities;
        search.clear();
        selectedRefs = [];
        fetchedIconGroups = ({});
        reload();
        visible = true;
        search.forceActiveFocus();
    }

    // Detiene la lectura propia y la da por obsoleta: ya no cuenta como carga.
    function stopReader(): void {
        readerCatalog = "";
        reader.running = false;
    }

    onVisibleChanged: if (!visible) stopReader()
    onCatalogChanged: if (readerCatalog !== catalog) stopReader()

    function openFirewall(): void {
        const controller = firewall;
        const targetScreen = screen;
        if (controller) {
            visible = false;
            controller.openOn(targetScreen);
        }
    }

    function reload(): void {
        entries = [];
        message = "";
        if (singleApp) {
            const spec = singleFlatpakApps[catalog];
            const app = maintenance.data[catalog];
            if (app?.id) {
                const cached = webIcons[catalog] || maintenance.data.web_icons?.[catalog];
                const summary = spec.summaryKey ? I18n.t(spec.summaryKey) : "";
                entries = [{ref: app.id, name: I18n.t(spec.labelKey), summary: summary, icon: app.icon, webIcon: cached}];
                selectedRefs = [app.id];
                if (!app.icon && !WebIcon.local(cached) && !fetchedIconGroups[spec.iconGroup] && !webIconsRunner.running) {
                    fetchedIconGroups = Object.assign({}, fetchedIconGroups, {[spec.iconGroup]: true});
                    webIconsRunner.arguments = ["web-icons", spec.iconGroup];
                    webIconsRunner.running = true;
                }
            }
        } else if (!reader.running && !needsFlathub) {
            readerCatalog = catalog;
            reader.arguments = [catalog];
            reader.running = true;
        }
    }

    function toggle(ref: string): void {
        if (flatpak)
            selectedRefs = [ref];
        else if (selectedRefs.includes(ref))
            selectedRefs = selectedRefs.filter(item => item !== ref);
        else if (selectedRefs.length < 100)
            selectedRefs = [...selectedRefs, ref];
    }

    function install(): void {
        if (needsFlathub)
            maintenance.run("add-flathub", "");
        else if (singleApp && selectedRefs.length)
            maintenance.run(catalog, "");
        else if (selectedRefs.length)
            maintenance.run(flatpak ? "install-flatpak-app" : "install-package", selectedRefs.join(" "));
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        onLoadingChanged: if (!loading && window.visible) window.reload()
        onLaunchFinished: (success, files) => {
            if (!success) window.message = "startmenu.terminal_failed";
        }
    }

    Loader {
        id: applications
        active: window.visible
        sourceComponent: ApplicationService {}
    }

    ScriptProcess {
        id: webIconsRunner
        script: "modules/startmenu/maintenance.py"
        onExited: code => {
            if (code !== 0)
                return;
            try {
                const parsed = JSON.parse(webIconsRunner.text);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                    const next = Object.assign({}, window.webIcons, parsed);
                    window.webIcons = next;
                    if (window.visible && window.singleApp && next[window.catalog])
                        window.reload();
                }
            } catch (error) {}
        }
    }

    ScriptProcess {
        id: reader
        script: "modules/startmenu/maintenance.py"
        onExited: code => {
            if (!window.visible)
                return;
            if (window.readerCatalog !== window.catalog) {
                Qt.callLater(window.reload);
                return;
            }
            if (code === 0) {
                try {
                    window.entries = JSON.parse(text);
                    return;
                } catch (error) {}
            }
            window.message = window.flatpak ? "startmenu.flathub_query_failed" : "startmenu.packages_unavailable";
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        Shortcut {
            sequence: "Escape"
            enabled: window.visible
            onActivated: window.visible = false
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacing

            TextField {
                id: search
                Layout.fillWidth: true
                placeholderText: I18n.t("startmenu.search")
                color: Theme.text
                placeholderTextColor: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                background: Rectangle {
                    color: Theme.surfaceGlass
                    radius: Theme.controlRadius
                    border.color: Theme.accent
                    border.width: Theme.borderWidth
                }
                onTextChanged: list.currentIndex = 0
                Keys.onDownPressed: list.incrementCurrentIndex()
                Keys.onUpPressed: list.decrementCurrentIndex()
                onAccepted: {
                    const ref = window.filtered[list.currentIndex]?.ref;
                    if (ref) window.toggle(ref);
                }
            }

            IconButton {
                label: "×"
                description: I18n.t("common.close_window")
                onClicked: window.visible = false
            }
        }

        ListView {
            id: list
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: window.filtered
            ScrollBar.vertical: ScrollBar {
                id: packageScrollBar
                HoverHandler {
                    enabled: packageScrollBar.enabled && packageScrollBar.interactive
                    cursorShape: Qt.PointingHandCursor
                }
            }
            highlight: Rectangle { color: Theme.surfaceGlass; radius: Theme.controlRadius }
            highlightMoveDuration: 0
            delegate: ListRow {
                id: row
                required property int index
                required property var modelData
                readonly property string appId: (window.flatpak && !window.singleApp
                    ? modelData.ref.split("/")[1] : modelData.ref) ?? ""
                readonly property var webIcon: WebIcon.select(modelData.webIcon, Theme.light)
                width: list.width
                height: contextLabel ? Theme.menuDetailHeight : Theme.menuRowHeight
                menuStyle: true
                label: Theme.plainText(modelData.name, 80)
                contextLabel: Theme.plainText(modelData.summary ?? "", 140)
                detail: window.selectedRefs.includes(modelData.ref) ? "✓" : ""
                icon: Icons.glyph(window.flatpak ? "flatpak" : "package")
                iconSource: applications.item?.appIcon([appId + ".desktop"],
                    [appId, modelData.icon || webIcon?.source || ""], "") ?? ""
                iconTone: String(iconSource) === webIcon?.source ? webIcon.tone : ""
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler {
                    onTapped: {
                        list.currentIndex = row.index;
                        window.toggle(row.modelData.ref);
                    }
                }
            }
        }

        Text {
            Layout.fillWidth: true
            text: I18n.t(window.message || (window.loading ? "startmenu.loading" : window.needsFlathub
                ? "startmenu.flathub_missing" : !window.filtered.length ? "startmenu.no_results" : ""))
            textFormat: Text.PlainText
            color: window.message ? Theme.warning : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
            visible: text !== ""
        }

        Text {
            id: firewallNote
            objectName: "localsendFirewallNote"
            Layout.fillWidth: true
            text: I18n.t("startmenu.localsend_firewall_note")
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            wrapMode: Text.Wrap
            visible: window.localsend
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacing

            IconButton {
                id: openFirewallButton
                objectName: "localsendOpenFirewall"
                visible: window.localsend && Boolean(window.firewall)
                icon: Icons.glyph("firewall")
                label: I18n.t("startmenu.localsend_open_firewall")
                onClicked: window.openFirewall()
            }

            Item { Layout.fillWidth: true }

            IconButton {
                label: I18n.t("startmenu.catalog_refresh")
                enabled: !window.loading && !maintenance.launching
                onClicked: maintenance.refresh()
            }
            IconButton {
                label: I18n.t(window.needsFlathub ? "startmenu.add_flathub" : "startmenu.install")
                enabled: !window.loading && !maintenance.launching && !!maintenance.data.foot
                    && (window.needsFlathub || window.selectedRefs.length > 0)
                onClicked: window.install()
            }
        }
    }
}
