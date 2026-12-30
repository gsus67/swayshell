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
    // closed nothing is on screen to protect: `open selinux` then shows SELinux at once (the close
    // button closes the window while the firewall works).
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
    // The booleans page also waits for the read of the booleans with a saved change (it asks for an
    // authorization): the page does not change while it is running.
    readonly property bool localBooleansWorking: Boolean(selinux && selinux.localBooleansLoading)
    // The firewall holds an authorization prompt: a change or the read with authorization is running
    // (`authorizing`: the plain reads of the state, the connections and the log never ask Polkit) or
    // the terminal that asks for the password is open.
    readonly property bool firewallAuthorizing: Boolean(firewall && (firewall.authorizing || firewall.terminalRunning))
    // One authorization prompt at a time across the window's services, one criterion for every control
    // that can open one (a change, a read with authorization, a terminal that asks for the sudo
    // password): it waits while ANOTHER service of the window holds a prompt, whatever page is on
    // screen (the window can be closed while a service works, and `open ...` then shows
    // another page). The holders are: the SELinux service (a boolean, a fix or the return to Enforcing,
    // its terminal, and the read of the permissive domains with the process of a dropped read, which
    // outlives the window that closed and ends by itself: `permissiveBusy`), the contexts service, the
    // firewall (`firewallAuthorizing`) and the terminal that installs the package of the alerts. Each
    // view gets what the OTHER services hold as `windowWorking`; its own service is in its own `busy`.
    // The read of the booleans with a saved change asks for an authorization too and has the same
    // dropped-read process, so it counts here: the other pages and changes wait for it.
    readonly property bool permissiveBusy: Boolean(selinux
        && (selinux.permissiveLoading || selinux.permissiveRunning
            || selinux.localBooleansLoading || selinux.localBooleansRunning))
    readonly property bool installTerminalRunning: Boolean(packageTerminal && packageTerminal.running)
    // The summary and the booleans (the SELinux service): the contexts, the firewall, the install terminal.
    readonly property bool otherServicesWorking: contextsWorking || firewallAuthorizing || installTerminalRunning
    readonly property bool contextsBlocked: selinuxWorking || firewallAuthorizing || installTerminalRunning
    readonly property bool firewallBlocked: selinuxWorking || contextsWorking || installTerminalRunning
    readonly property bool alertsBlocked: firewallAuthorizing || installTerminalRunning
    readonly property bool alertsWorking: selinuxWorking || contextsWorking
    readonly property bool pageLocked: open && ((page === "firewall" && firewallWorking)
        || (page === "selinux" && summaryWorking)
        || (page === "booleans" && (selinuxWorking || localBooleansWorking))
        || (page === "contexts" && contextsWorking) || (page === "alerts" && alertsWorking))
    // The window gives the keyboard up (the agent of Polkit needs it to ask for the authorization)
    // while ANY of its services works, whatever the page on screen: the window may have been closed
    // with a change running and `open ...` shows another page again, and the prompt of Polkit of the
    // service that works must never be covered. That is the firewall, the SELinux service (a boolean,
    // a fix or the return to Enforcing), the contexts, the read of the permissive domains and the
    // process of a stopped read. The firewall counts as working on its own page (its reads are on screen
    // and the page stays locked meanwhile); on any other page it releases the keyboard only while it can
    // ask for an authorization (`firewallAuthorizing`): its plain reads never ask Polkit.
    readonly property bool keyboardReleased: Boolean(firewallAuthorizing || (page === "firewall" && firewallWorking)
        || selinuxWorking || contextsWorking || summaryWorking || permissiveBusy)
    // The surface is hidden while the terminal asks for the sudo password, whatever the page: the
    // frame on the Overlay layer must never cover that terminal. The state is kept and the window
    // reappears when it ends.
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
            // without saying from when it is. Its read, if any, is dropped (its answer is not taken)
            // but not killed: its authorization prompt would stay open, so the service keeps it as
            // running until the helper ends by itself. The preview goes.
            selinux.forgetPermissive();
            // Likewise the names of the booleans with a saved change and their read.
            selinux.forgetLocalBooleans();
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
                // Sin teclado cuando `keyboardReleased` lo dice (el agente de polkit lo necesita
                // para pedir la autorización).
                WlrLayershell.keyboardFocus: visible && !overlay.keyboardReleased
                    ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
                surfaceFormat.opaque: false
                color: Theme.clear
                // The surface covers the screen so the frame can move over it, but it takes the pointer
                // only over the frame: the rest of the desktop stays usable.
                mask: Region { item: windowBody.frameItem }

                SecurityWindowBody {
                    id: windowBody
                    anchors.fill: parent
                    controller: overlay
                }
            }
        }
    }
}
