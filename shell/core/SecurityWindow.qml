pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland

// One Security window with a sidebar (tabs on a narrow screen): SELinux (summary, booleans and file
// contexts and ports) and Firewall. openOn(screen, page) opens it on "selinux", "booleans", "contexts"
// or "firewall" (the default). Nothing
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

    // The Firewall page is reading or working, or the terminal is asking for the password: while
    // the window is open the page must not change to another one, so that the operation in
    // progress (or the authorization/polkit notice) is not lost from sight. Once the window is
    // closed nothing is on screen to protect: `open selinux` then shows SELinux at once (a click
    // outside closes the window while the firewall works; only the password prompt blocks it).
    readonly property bool firewallWorking: Boolean(firewall && (firewall.busy || firewall.terminalRunning))
    // The same holds for the booleans page while a change is applied or its terminal is open.
    readonly property bool selinuxWorking: Boolean(selinux && (selinux.applying || selinux.terminalRunning))
    readonly property bool contextsWorking: Boolean(contexts && (contexts.applying || contexts.terminalRunning
        || contexts.terminalStarting))
    readonly property bool pageLocked: open && ((page === "firewall" && firewallWorking)
        || (page === "booleans" && selinuxWorking) || (page === "contexts" && contextsWorking))
    // The surface is hidden while the terminal asks for the sudo password, whatever the page: the
    // full-screen Overlay layer must never cover that terminal (a click outside is ignored then,
    // so only Esc would close it). The state is kept and the window reappears when it ends.
    readonly property bool surfaceVisible: open && !Boolean(firewall && firewall.terminalRunning)
        && !Boolean(selinux && selinux.terminalRunning) && !Boolean(contexts && contexts.terminalRunning)

    signal closed()
    // The page on screen changed while the window was open: the content moves the keyboard focus.
    signal focusRequested()

    function validPage(value: var): string {
        return value === "selinux" || value === "booleans" || value === "contexts" ? value : "firewall";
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
        }
    }

    // Reads again only what the page on screen shows: the booleans page loads the booleans (and
    // not the summary), the contexts page reads nothing (its first read is an explicit step that
    // asks for authorization), the other two read their own state.
    function refresh(): void {
        if (page === "contexts")
            return;
        if (page === "booleans") {
            if (selinux)
                selinux.loadBooleans();
            return;
        }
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
                // nunca depende del estado del cortafuegos) ni mientras se aplica un booleano
                // o un contexto o puerto (el agente de polkit necesita el teclado para pedir la
                // autorización).
                WlrLayershell.keyboardFocus: visible && !(overlay.page === "firewall" && overlay.firewall
                    && overlay.firewall.busy) && !(overlay.page === "booleans" && overlay.selinuxWorking)
                    && !(overlay.page === "contexts" && overlay.contextsWorking)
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
