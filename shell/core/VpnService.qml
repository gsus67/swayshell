pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Item {
    id: service

    property var snapshot: ({ tunnels: [], active: null, connected: null })
    property string launchError: ""
    // Process no avisa de running hasta que el hijo arranca: la petición ocupa el servicio desde ya.
    property bool reading: false
    readonly property bool busy: reading || maintenance.launching
    // Una interfaz levantada no está conectada hasta que el otro extremo responde.
    readonly property string iconState: snapshot.connected === true ? "active"
        : snapshot.active === true ? "connecting"
        : snapshot.active === false ? "inactive" : "unknown"
    // The project's own WireGuard icon only appears while a WireGuard tunnel is up or raised, never from a startup probe.
    readonly property bool wireguardActive: snapshot.tunnels?.some(tunnel => tunnel.active && tunnel.kind === "wireguard") ?? false
    readonly property bool pending: snapshot.tunnels?.some(tunnel => tunnel.active && !tunnel.connected) ?? false
    property int checks: 0
    readonly property int maxChecks: 8
    property int fastInterval: 2000
    property int slowInterval: 15000
    property int requests: 0
    property int checkedRequest: 0

    function run(action: string, value = ""): void {
        if (busy)
            return;
        launchError = "";
        requests += 1;
        checks = 0;
        reader.arguments = action === "list" ? [action] : [action, value];
        reading = true;
        reader.running = true;
    }

    function install(): void {
        if (!busy && snapshot.installable) {
            launchError = "";
            maintenance.run("install-component", "wireguard");
        }
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        data: ({ foot: service.snapshot.installable })
        onLaunchFinished: success => {
            if (!success)
                service.launchError = "startmenu.terminal_failed";
        }
    }

    ScriptProcess {
        id: reader
        script: "../lib/swayshell/vpn.py"
        // También se emite si el proceso no llega a arrancar, caso en el que no hay exited.
        onRunningChanged: if (!running) service.reading = false
        onExited: code => {
            if (code === 0) {
                try {
                    service.snapshot = JSON.parse(reader.text);
                    return;
                } catch (error) {}
            }
            service.snapshot = { tunnels: [], active: null, connected: null, message: "vpn.list_failed" };
        }
    }

    // Sondeo acotado mientras un túnel activo siga sin respuesta: cinco comprobaciones seguidas,
    // tres espaciadas y se detiene. Cada acción del usuario (abrir el panel, Actualizar, conectar,
    // desconectar, eliminar o importar) inicia una serie que termina aunque se cierre el panel.
    // Al arrancar no hay ninguna: sin una acción no se conoce ningún túnel.
    Timer {
        interval: service.checks < 5 ? service.fastInterval : service.slowInterval
        repeat: true
        running: service.checks < service.maxChecks && service.pending && !service.busy && !watcher.running
        onTriggered: {
            service.checks += 1;
            service.checkedRequest = service.requests;
            watcher.arguments = ["list"];
            watcher.running = true;
        }
    }

    // Aparte de reader para que la comprobación no bloquee los controles del panel.
    ScriptProcess {
        id: watcher
        script: "../lib/swayshell/vpn.py"
        onExited: code => {
            // Una petición posterior del usuario deja obsoleto este resultado.
            if (code !== 0 || service.checkedRequest !== service.requests)
                return;
            try {
                const next = JSON.parse(watcher.text);
                // El aviso de una acción fallida tiene prioridad sobre el de la comprobación.
                next.message = service.snapshot.message || next.message;
                // Sin cambios no se toca la lista: reasignarla la devolvería al principio.
                if (JSON.stringify(next) !== JSON.stringify(service.snapshot))
                    service.snapshot = next;
            } catch (error) {}
        }
    }
}
