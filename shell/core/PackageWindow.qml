pragma ComponentBehavior: Bound
import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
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
    readonly property var singleFlatpakApps: ({
        heroic: {labelKey: "startmenu.game_heroic", summaryKey: ""},
        localsend: {labelKey: "startmenu.localsend", summaryKey: "startmenu.localsend_summary"},
        bitwarden: {labelKey: "startmenu.bitwarden", summaryKey: "startmenu.bitwarden_summary"},
        rustdesk: {labelKey: "startmenu.rustdesk", summaryKey: "startmenu.rustdesk_summary"}
    })
    readonly property bool singleApp: Object.prototype.hasOwnProperty.call(singleFlatpakApps, catalog)
    readonly property bool heroic: catalog === "heroic"
    readonly property bool localsend: catalog === "localsend"
    readonly property bool flatpak: singleApp || catalog === "flatpak-apps"
    readonly property bool removal: catalog.startsWith("remove-")
    readonly property bool webForm: catalog === "install-web-apps"
    readonly property bool exePicker: catalog === "run-exe"
    readonly property bool singleChoice: flatpak || ["remove-flatpak", "remove-web-apps"].includes(catalog)
    readonly property string catalogGlyph: flatpak || catalog === "remove-flatpak" ? "flatpak"
        : catalog === "remove-web-apps" ? "web" : "package"
    readonly property bool needsFlathub: flatpak && !maintenance.data.flathub
    readonly property bool loading: maintenance.loading || (reader.running && readerCatalog === catalog && visible)
    readonly property var filtered: {
        const query = search.text.trim().toLowerCase();
        return query ? entries.filter(entry => entry.name.toLowerCase().includes(query)
            || entry.ref.toLowerCase().includes(query) || entry.summary?.toLowerCase().includes(query)) : entries;
    }

    title: I18n.t(removal ? "startmenu.remove" : webForm ? "startmenu.web_apps"
        : exePicker ? "startmenu.game_run_exe" : flatpak ? "startmenu.flatpak" : "startmenu.packages")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.85 || 640, Theme.menuWidth * 1.6)
    implicitHeight: Math.min(screen?.height * 0.8 || 480, Theme.menuRowHeight * 14)
    color: Theme.panelBackground

    function openCatalog(flatpak: bool, target: var, capabilities: var, featured = false): void {
        const appKey = featured === true ? "heroic"
            : typeof featured === "string" && Object.prototype.hasOwnProperty.call(singleFlatpakApps, featured)
                ? featured : "";
        openList(appKey || (flatpak ? "flatpak-apps" : "native-packages"), target, capabilities);
    }

    // What to uninstall: a removal list of maintenance.py, picked here.
    function openRemoval(action: string, target: var, capabilities: var): void {
        openList(action, target, capabilities);
    }

    function openList(name: string, target: var, capabilities: var): void {
        // Un selector que quedó abierto es de la lista anterior.
        closeExecutableDialog();
        visible = false;
        screen = target;
        catalog = name;
        maintenance.loading = false;
        maintenance.data = capabilities;
        search.clear();
        address.clear();
        selectedRefs = [];
        reload();
        visible = true;
        if (exePicker) {
            // El campo de texto está oculto: el foco va al botón que abre el selector.
            actionButton.forceActiveFocus();
            pickExecutable();
        } else {
            search.forceActiveFocus();
        }
    }

    // Un selector nuevo en cada apertura: en Qt 6.12 asignar '' a selectedFile no lo vacía, y la
    // elección anterior no debe contar como nueva.
    function pickExecutable(): void {
        closeExecutableDialog();
        executableDialog.active = true;
        executableDialog.item.open();
    }

    function closeExecutableDialog(): void {
        executableDialog.item?.close();
        executableDialog.active = false;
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
                const summary = spec.summaryKey ? I18n.t(spec.summaryKey) : "";
                entries = [{ref: app.id, name: I18n.t(spec.labelKey), summary: summary, icon: app.icon,
                            webIcon: maintenance.data.web_icons?.[catalog]}];
                selectedRefs = [app.id];
            }
        } else if (!reader.running && !needsFlathub && !webForm && !exePicker) {
            readerCatalog = catalog;
            reader.arguments = removal ? ["removable", catalog] : [catalog];
            reader.running = true;
        }
    }

    function toggle(ref: string): void {
        if (singleChoice)
            selectedRefs = [ref];
        else if (selectedRefs.includes(ref))
            selectedRefs = selectedRefs.filter(item => item !== ref);
        else if (selectedRefs.length < 100)
            selectedRefs = [...selectedRefs, ref];
    }

    function install(): void {
        if (exePicker) {
            pickExecutable();
        } else if (webForm) {
            // The address goes first, so it cannot hold a space; the name may.
            const url = address.text.trim();
            if (/\s/.test(url))
                message = "startmenu.web_app_url_invalid";
            else if (url && search.text.trim())
                maintenance.run(catalog, url + " " + search.text.trim());
        } else if (removal) {
            if (selectedRefs.length)
                maintenance.run(catalog, selectedRefs.join(" "));
        } else if (needsFlathub)
            maintenance.run("add-flathub", "");
        else if (singleApp && selectedRefs.length)
            maintenance.run(catalog, "");
        else if (selectedRefs.length)
            maintenance.run(flatpak ? "install-flatpak-app" : "install-package", selectedRefs.join(" "));
    }

    // Intro en el formulario: pasa al campo que falta y, con los dos, envía.
    function submitWebForm(): void {
        if (!search.text.trim())
            search.forceActiveFocus();
        else if (!address.text.trim())
            address.forceActiveFocus();
        else
            install();
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        followRemovals: true
        onLoadingChanged: if (!loading && window.visible) window.reload()
        // Lo desinstalado sale de la lista: se vuelve a leer al acabar la tarea.
        onTaskEnded: {
            if (window.visible && window.removal) {
                window.stopReader();
                maintenance.refresh();
            }
        }
        onLaunchFinished: (success, files) => {
            if (!success) {
                window.message = "startmenu.terminal_failed";
            } else if (window.exePicker) {
                // Ya lanzado, no queda nada que mostrar.
                window.visible = false;
            } else if (!window.singleApp) {
                // El formulario web conserva lo escrito: la tarea aún puede rechazar la dirección.
                // Lo ya enviado no puede volver a viajar en el envío siguiente.
                window.selectedRefs = [];
            }
        }
    }

    Loader {
        id: executableDialog
        active: false
        sourceComponent: FileDialog {
            title: I18n.t("startmenu.exe_path")
            fileMode: FileDialog.OpenFile
            currentFolder: StandardPaths.writableLocation(StandardPaths.HomeLocation)
            // Las clases de caracteres admiten cualquier combinación de mayúsculas.
            nameFilters: [".exe .msi (*.[eE][xX][eE] *.[mM][sS][iI])"]
            onAccepted: {
                let path = "";
                try {
                    const url = String(selectedFile);
                    if (url.startsWith("file:///"))
                        path = decodeURIComponent(url.slice("file://".length));
                } catch (error) {
                    // A path with invalid URL encoding cannot be used as a local file.
                }
                if (window.exePicker) {
                    window.message = path ? "" : "startmenu.exe_path_invalid";
                    if (path)
                        maintenance.run("run-exe", path);
                }
                // Lo último: destruye este selector.
                window.closeExecutableDialog();
            }
            onRejected: {
                // Sin archivo elegido la ventana no tiene nada que mostrar.
                if (window.exePicker)
                    window.visible = false;
                window.closeExecutableDialog();
            }
        }
    }

    Loader {
        id: applications
        active: window.visible
        sourceComponent: ApplicationService {}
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
                    // Lo que ya no está en la lista no se puede desmarcar: fuera.
                    window.selectedRefs = window.selectedRefs.filter(
                        ref => window.entries.some(entry => entry.ref === ref));
                    return;
                } catch (error) {}
            }
            window.selectedRefs = [];
            window.message = window.flatpak ? "startmenu.flathub_query_failed"
                : window.removal && window.singleChoice ? "startmenu.removal_list_unavailable"
                    : "startmenu.packages_unavailable";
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

        Text {
            Layout.fillWidth: true
            visible: window.webForm
            text: I18n.t("startmenu.web_name_field")
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacing

            TextField {
                id: search
                Layout.fillWidth: true
                visible: !window.exePicker
                placeholderText: window.webForm ? "" : I18n.t("startmenu.search")
                Accessible.name: I18n.t(window.webForm ? "startmenu.web_name_field" : "startmenu.search")
                color: Theme.text
                placeholderTextColor: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                background: Rectangle {
                    color: Theme.surfaceGlass
                    radius: Theme.controlRadius
                    border.color: search.activeFocus ? Theme.accent : Theme.muted
                    border.width: Theme.borderWidth
                }
                onTextChanged: list.currentIndex = 0
                Keys.onDownPressed: list.incrementCurrentIndex()
                Keys.onUpPressed: list.decrementCurrentIndex()
                onAccepted: {
                    if (window.webForm) {
                        window.submitWebForm();
                        return;
                    }
                    const ref = window.filtered[list.currentIndex]?.ref;
                    if (ref) window.toggle(ref);
                }
            }

<<<<<<< HEAD
            CloseButton {
=======
            Item {
                Layout.fillWidth: true
                visible: window.exePicker
            }

            IconButton {
                label: "×"
>>>>>>> origin/main
                description: I18n.t("common.close_window")
                onClicked: window.visible = false
            }
        }

        Text {
            Layout.fillWidth: true
            visible: window.webForm
            text: I18n.t("startmenu.web_url_field")
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        TextField {
            id: address
            Layout.fillWidth: true
            visible: window.webForm
            Accessible.name: I18n.t("startmenu.web_url_field")
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            background: Rectangle {
                color: Theme.surfaceGlass
                radius: Theme.controlRadius
                border.color: address.activeFocus ? Theme.accent : Theme.muted
                border.width: Theme.borderWidth
            }
            onTextChanged: window.message = ""
            onAccepted: window.submitWebForm()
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
                readonly property string appId: (window.catalogGlyph === "flatpak" && !window.singleApp
                    ? modelData.ref.split("/")[1] : modelData.ref) ?? ""
                readonly property var webIcon: WebIcon.select(modelData.webIcon)
                width: list.width
                height: contextLabel ? Theme.menuDetailHeight : Theme.menuRowHeight
                menuStyle: true
                label: Theme.plainText(modelData.name, 80)
                contextLabel: Theme.plainText(modelData.summary ?? "", 140)
                detail: window.selectedRefs.includes(modelData.ref) ? "✓" : ""
                accessibleDescription: window.selectedRefs.includes(modelData.ref) ? I18n.t("startmenu.selected") : ""
                icon: Icons.glyph(window.catalogGlyph)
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
                ? "startmenu.flathub_missing" : !window.filtered.length && !window.webForm && !window.exePicker
                    ? "startmenu.no_results" : ""))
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
                // El formulario web y el selector no muestran ninguna lista.
                visible: !window.webForm && !window.exePicker
                enabled: !window.loading && !maintenance.launching
                onClicked: maintenance.refresh()
            }
            IconButton {
                id: actionButton
                label: I18n.t(window.removal ? "startmenu.remove" : window.exePicker ? "startmenu.choose_file"
                    : window.needsFlathub ? "startmenu.add_flathub" : "startmenu.install")
                enabled: !window.loading && !maintenance.launching && !!maintenance.data.foot
                    && (window.exePicker || window.needsFlathub || window.selectedRefs.length > 0
                        || window.webForm && search.text.trim() !== "" && address.text.trim() !== "")
                onClicked: window.install()
            }
        }
    }
}
