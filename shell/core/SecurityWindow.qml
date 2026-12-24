pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland

// One Security window with a sidebar (tabs on a narrow screen): SELinux (summary, booleans, file
// contexts and ports, and denial alerts) and Firewall. openOn(screen, page) opens it on "selinux",
// "booleans", "contexts", "alerts" or "firewall" (the default). Nothing
// is read until it opens: the page that opens refreshes only its own service.
// The content (sidebar, tabs, pages, keyboard) is SecurityWindowBody.qml.
Scope {
    id: overlay

    readonly property var pages: [
        {id: "selinux", groupKey: "security.nav_selinux", labelKey: "security.nav_selinux_summary",
            tabKey: "security.nav_selinux"},
        {id: "booleans", groupKey: "security.nav_selinux", labelKey: "security.nav_selinux_booleans",
            tabKey: "security.nav_selinux_booleans"},
        {id: "contexts", groupKey: "security.nav_selinux", labelKey: "security.nav_selinux_contexts",
            tabKey: "security.nav_selinux_contexts"},
        {id: "alerts", groupKey: "security.nav_selinux", labelKey: "security.nav_selinux_alerts",
            tabKey: "security.nav_selinux_alerts"},
        {id: "firewall", groupKey: "security.nav_firewall_group", labelKey: "security.nav_firewall",
            tabKey: "security.nav_firewall"}
    ]

    property bool open: false
    property var screen: null
    property string page: "firewall"
    // The section the window was last on in this session: `open security` goes back to it.
    property string lastPage: "selinux"
    property var firewall: defaultFirewall
    property var selinux: defaultSelinux
    property var contexts: defaultContexts
    // The terminal the alerts page opens to install its missing package.
    property var packageTerminal: defaultPackageTerminal

    // The Firewall page is reading or working, or the terminal is asking for the password: while
    // the window is open the page must not change to another one, so that the operation in
    // progress (or the authorization/polkit notice) is not lost from sight. Once the window is
    // closed nothing is on screen to protect: `open selinux` then shows SELinux at once (a click
    // outside closes the window while the firewall works; only the password prompt blocks it).
    readonly property bool firewallWorking: Boolean(firewall && (firewall.busy || firewall.terminalRunning))
    // The same holds for the booleans page while a change is applied or its terminal is open.
    readonly property bool selinuxWorking: Boolean(selinux && (selinux.applying || selinux.terminalRunning
        || selinux.actionApplying))
    readonly property bool contextsWorking: Boolean(contexts && (contexts.applying || contexts.terminalRunning
        || contexts.terminalStarting))
    // The summary only waits for its return to Enforcing; the alerts page waits for any change, as its
    // fixes, undos and retries run on both services.
    readonly property bool modeWorking: Boolean(selinux && selinux.actionApplying)
    // The summary also waits for the read of the permissive domains, which asks for an authorization:
    // no other page (and so no other change) is shown and the summary is not read again meanwhile.
    readonly property bool permissiveWorking: Boolean(selinux && selinux.permissiveLoading)
    readonly property bool summaryWorking: modeWorking || permissiveWorking
    readonly property bool alertsWorking: selinuxWorking || contextsWorking
    readonly property bool pageLocked: open && ((page === "firewall" && firewallWorking)
        || (page === "selinux" && summaryWorking) || (page === "booleans" && selinuxWorking)
        || (page === "contexts" && contextsWorking) || (page === "alerts" && alertsWorking))
    // The surface is hidden while the terminal asks for the sudo password, whatever the page: the
    // full-screen Overlay layer must never cover that terminal (a click outside is ignored then,
    // so only Esc would close it). The state is kept and the window reappears when it ends.
    readonly property bool surfaceVisible: open && !Boolean(firewall && firewall.terminalRunning)
        && !Boolean(selinux && selinux.terminalRunning) && !Boolean(contexts && contexts.terminalRunning)
        && !Boolean(packageTerminal && packageTerminal.running)

    signal closed()
    // The page on screen changed while the window was open: the content moves the keyboard focus.
    signal focusRequested()

    function validPage(value: var): string {
        return value === "selinux" || value === "booleans" || value === "contexts" || value === "alerts"
            ? value : "firewall";
    }

    // Shows `next` unless the current page is locked; true when the page changed.
    function applyPage(next: string): bool {
        if (pageLocked)
            return false;
        lastPage = next;
        if (next === page)
            return false;
        page = next;
        return true;
    }

    function openOn(targetScreen: var, targetPage: var): void {
        if (targetScreen)
            screen = targetScreen;
        const wasOpen = open;
        const changed = applyPage(validPage(targetPage));
        open = true;
        refresh();
        if (wasOpen && changed)
            focusRequested();
    }

    // The IPC entry (`open firewall`, `open selinux`, `open security`): "security" goes back to
    // the section visited last (SELinux in a new session), the other two keep their own page.
    function openModule(targetScreen: var, moduleId: string): void {
        openOn(targetScreen, moduleId === "security" ? lastPage : moduleId === "firewall" ? "firewall" : "selinux");
    }

    function close(): void {
        if (open) {
            open = false;
            closed();
            stopReads();
        }
    }

    function dropPortFixPreview(): void {
        if (selinux)
            selinux.dropPortFixPreview();
    }

    // Closing ends the SELinux reads still running (DISENO-SELINUX-FIREWALL.md, section 3.2): no
    // page is left to show them. A change in progress is never cut short.
    function stopReads(): void {
        if (selinux) {
            if (selinux.loading)
                selinux.stopProcess();
            if (selinux.booleansLoading)
                selinux.stopBooleans();
            if (selinux.alertsLoading)
                selinux.stopAlerts();
            if (selinux.previewLoading)
                selinux.clearPreview();
            if (selinux.actionPreviewLoading)
                selinux.clearActionPreview();
            // The list of the permissive domains is not kept: it would be shown again, on opening,
            // without saying from when it is. It also ends its read and its preview, if any.
            selinux.forgetPermissive();
        }
        if (contexts) {
            if (contexts.reading)
                contexts.stopRead();
            if (contexts.previewLoading)
                contexts.clearPreview();
        }
    }

    // Reads again only what the page on screen shows: the booleans page loads the booleans (and
    // not the summary), the contexts and alerts pages read nothing (their first read is an explicit
    // step), the other two read their own state. A new summary does not keep the permissive domains
    // read before (the SELinux service forgets them on every summary read): they would sit next to it
    // as if they were from the same moment (the page asks for them again, with their authorization).
    function refresh(): void {
        if (page === "contexts" || page === "alerts")
            return;
        if (page === "booleans") {
            if (selinux)
                selinux.loadBooleans();
            return;
        }
        // Reading the summary ends the read of the permissive domains that waits for its authorization
        // (the IPC `open selinux` reaches this with the page already on screen).
        if (page === "selinux" && permissiveWorking)
            return;
        const service = page === "selinux" ? selinux : firewall;
        if (service)
            service.refresh();
    }

    function selectPage(targetPage: var): void {
        if (!applyPage(validPage(targetPage)))
            return;
        refresh();
        focusRequested();
    }

    FirewallService {
        id: defaultFirewall
    }

    SelinuxService {
        id: defaultSelinux
    }

    SelinuxContextsService {
        id: defaultContexts
    }

    // A port fix of an alert runs on the SELinux service; the rules it outdates are cached by the other
    // one. Wired here: the pages are destroyed with the window, the services are not.
    Connections {
        target: overlay.selinux
        ignoreUnknownSignals: true

        function onPortRulesTouched(): void {
            if (overlay.contexts)
                overlay.contexts.dropPorts();
        }
    }

    // The preview of a port fix keeps the lists of the contexts page it was made with: when they
    // change, the preview goes, whatever the page on screen allows.
    Connections {
        target: overlay.contexts
        ignoreUnknownSignals: true

        function onLocalPortsChanged(): void {
            overlay.dropPortFixPreview();
        }

        function onPolicyPortsChanged(): void {
            overlay.dropPortFixPreview();
        }
    }

    SelinuxPackageTerminal {
        id: defaultPackageTerminal
        selinux: overlay.selinux
    }

    Loader {
        id: windowLoader
        active: overlay.open

        sourceComponent: Component {
            PanelWindow {
                id: win

                screen: overlay.screen
                // Oculta la superficie mientras la terminal pide la clave (sudo), en cualquier
                // página y sin cerrar el estado: al terminar (onExited -> refresh) reaparece con
                // datos nuevos y nunca tapa la terminal de la clave.
                visible: overlay.surfaceVisible
                anchors { top: true; bottom: true; left: true; right: true }
                exclusionMode: ExclusionMode.Ignore
                WlrLayershell.layer: WlrLayer.Overlay
                // Sin teclado mientras el cortafuegos trabaja (solo en su página: la de SELinux
                // nunca depende del estado del cortafuegos) ni mientras se aplica un booleano,
                // un contexto o puerto, una solución de un aviso, la vuelta a Enforcing o la lectura
                // de los dominios permisivos (el agente de polkit necesita el teclado para pedir la
                // autorización).
                WlrLayershell.keyboardFocus: visible && !(overlay.page === "firewall" && overlay.firewall
                    && overlay.firewall.busy) && !(overlay.page === "booleans" && overlay.selinuxWorking)
                    && !(overlay.page === "contexts" && overlay.contextsWorking)
                    && !(overlay.page === "selinux" && overlay.summaryWorking)
                    && !(overlay.page === "alerts" && overlay.alertsWorking)
                    ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
                surfaceFormat.opaque: false
                color: Theme.clear

                SecurityWindowBody {
                    anchors.fill: parent
                    controller: overlay
                }
            }
        }
    }
}
